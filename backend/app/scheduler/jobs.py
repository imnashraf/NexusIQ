from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db.models import SourceRegistry
from app.db.session import get_session_factory
from app.workflows.explainer_promoter import flag_stale_explainers_for_urls
from app.workflows.weekly_pulse import WeeklyPulseRunResult, run_weekly_pulse_workflow
from ingestion.corpus_runner import CorpusRefreshSummary, refresh_official_corpus

logger = logging.getLogger(__name__)


class PulseRunConflictError(Exception):
    """Raised when an overlapping Workflow 1 weekly pulse run is already active (OPS-01)."""


class WeeklyPulseRunLock:
    """Thread-safe lock preventing overlapping Workflow 1 runs for the same window."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._active_windows: set[str] = set()

    @contextlib.contextmanager
    def acquire(self, window_key: str = "default") -> Iterator[None]:
        with self._guard:
            if window_key in self._active_windows or "__global__" in self._active_windows:
                raise PulseRunConflictError(
                    f"Weekly pulse run already in progress for window '{window_key}'."
                )
            self._active_windows.add(window_key)
        try:
            yield
        finally:
            with self._guard:
                self._active_windows.discard(window_key)


_PULSE_RUN_LOCK = WeeklyPulseRunLock()


def get_pulse_run_lock() -> WeeklyPulseRunLock:
    """Return the shared WeeklyPulseRunLock instance."""
    return _PULSE_RUN_LOCK


@dataclass(frozen=True, slots=True)
class ScheduledPulseJobResult:
    """Summary emitted by a scheduled or manual Workflow 1 run."""

    executed: bool
    skipped_reason: str | None = None
    pulse_id: str | None = None
    explainer_id: str | None = None
    staged_action_ids: tuple[str, ...] = ()


def run_locked_weekly_pulse(
    session: Session,
    *,
    batch_id: str | None = None,
    week_start: datetime | None = None,
    week_end: datetime | None = None,
    settings: Settings | None = None,
    run_lock: WeeklyPulseRunLock | None = None,
) -> WeeklyPulseRunResult:
    """Execute Workflow 1 under an exclusive run lock (OPS-01)."""
    lock = run_lock or _PULSE_RUN_LOCK
    if week_start and week_end:
        window_key = f"{week_start.date().isoformat()}:{week_end.date().isoformat()}"
    elif batch_id:
        window_key = f"batch:{batch_id}"
    else:
        window_key = "__global__"

    with lock.acquire(window_key):
        return run_weekly_pulse_workflow(
            session,
            batch_id=batch_id,
            week_start=week_start,
            week_end=week_end,
            settings=settings,
        )


def run_scheduled_weekly_pulse(
    *,
    session_factory: Callable[[], Session] | None = None,
    settings: Settings | None = None,
    run_lock: WeeklyPulseRunLock | None = None,
) -> ScheduledPulseJobResult:
    """Scheduled weekly trigger running Workflow 1 up to the Human Approval Gate."""
    active_settings = settings or get_settings()
    factory = session_factory or get_session_factory(active_settings.DATABASE_URL)

    with factory() as session:
        try:
            result = run_locked_weekly_pulse(
                session,
                settings=active_settings,
                run_lock=run_lock,
            )
            logger.info(
                "Scheduled Weekly Pulse staged (pulse_id=%s, explainer_id=%s, actions=%d)",
                result.pulse.id,
                result.explainer.id,
                len(result.approval_actions),
            )
            return ScheduledPulseJobResult(
                executed=True,
                pulse_id=result.pulse.id,
                explainer_id=result.explainer.id,
                staged_action_ids=tuple(a.id for a in result.approval_actions),
            )
        except PulseRunConflictError as exc:
            logger.info("Skipped scheduled weekly pulse: %s", exc)
            return ScheduledPulseJobResult(executed=False, skipped_reason=str(exc))
        except ValueError as exc:
            logger.info("Skipped scheduled weekly pulse (no eligible reviews): %s", exc)
            return ScheduledPulseJobResult(executed=False, skipped_reason=str(exc))


def run_scheduled_corpus_refresh(
    *,
    session_factory: Callable[[], Session] | None = None,
    settings: Settings | None = None,
) -> CorpusRefreshSummary:
    """Periodic official corpus refresh job keeping source_registry timestamps fresh."""
    active_settings = settings or get_settings()
    factory = session_factory or get_session_factory(active_settings.DATABASE_URL)
    with factory() as session:
        before_hashes = {
            row.url: row.content_hash for row in session.scalars(select(SourceRegistry)).all()
        }
        summary = refresh_official_corpus(session)
        after_hashes = {
            row.url: row.content_hash for row in session.scalars(select(SourceRegistry)).all()
        }
        changed_urls = {
            url
            for url, new_hash in after_hashes.items()
            if before_hashes.get(url) is not None and before_hashes.get(url) != new_hash
        }
        if changed_urls:
            flagged = flag_stale_explainers_for_urls(session, changed_urls)
            if flagged:
                session.commit()
                logger.info("Flagged %d stale explainers after corpus update.", len(flagged))
        logger.info(
            "Scheduled corpus refresh completed (total=%d, succeeded=%d, failed=%d)",
            summary.total_sources,
            summary.succeeded,
            summary.failed,
        )
        return summary


class WeeklyPulseScheduler:
    """Lightweight asyncio periodic scheduler for Workflow 1 weekly pulse runs."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(), name="nexusiq-weekly-pulse-scheduler")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _loop(self) -> None:
        interval_seconds = max(60, self.settings.WEEKLY_PULSE_INTERVAL_HOURS * 3600)
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval_seconds)
            except TimeoutError:
                await asyncio.to_thread(run_scheduled_weekly_pulse, settings=self.settings)


if __name__ == "__main__":
    import argparse

    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description="NexusIQ scheduled worker entrypoint")
    parser.add_argument(
        "--mode",
        choices=("pulse", "refresh", "all"),
        default="all",
        help="Job mode: weekly pulse, official corpus refresh, or both.",
    )
    args = parser.parse_args()

    if args.mode in ("refresh", "all"):
        refresh_summary = run_scheduled_corpus_refresh()
        logger.info(
            "Corpus refresh complete at %s: total=%d, succeeded=%d, failed=%d",
            datetime.now(UTC).isoformat(),
            refresh_summary.total_sources,
            refresh_summary.succeeded,
            refresh_summary.failed,
        )

    if args.mode in ("pulse", "all"):
        outcome = run_scheduled_weekly_pulse()
        logger.info(
            "Weekly pulse job finished at %s: executed=%s, reason=%s",
            datetime.now(UTC).isoformat(),
            outcome.executed,
            outcome.skipped_reason,
        )
