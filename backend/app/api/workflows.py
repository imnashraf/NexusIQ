from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.db.models import (
    ApprovalAction,
    CanonicalExplainer,
    RecurringQuerySignal,
    ReviewTheme,
    WeeklyPulse,
)
from app.db.session import get_db
from app.scheduler.jobs import PulseRunConflictError, run_locked_weekly_pulse

router = APIRouter(tags=["workflows", "pulses"])


class WeeklyPulseRunIn(BaseModel):
    """Optional parameters for triggering Workflow 1."""

    batch_id: str | None = None
    week_start: datetime | None = None
    week_end: datetime | None = None


class ReviewThemeOut(BaseModel):
    """Clustered Play Store complaint theme."""

    id: str
    pulse_id: str
    theme_name: str
    review_count: int
    is_top_3: bool
    confusion_summary: str
    supporting_review_ids: list[str]


class CanonicalExplainerSummaryOut(BaseModel):
    """Canonical Explainer staged alongside a Weekly Product Pulse."""

    id: str
    pulse_id: str | None
    title: str
    bullets: list[str]
    official_links: list[str]
    approval_status: str
    last_updated: datetime
    reuse_count: int


class StagedApprovalActionOut(BaseModel):
    """Pending external MCP action bound to a deterministic content_hash."""

    id: str
    entity_type: str
    entity_id: str
    action_type: str
    target_ref: str
    payload_snapshot: dict[str, Any]
    content_hash: str
    status: str
    error_message: str | None
    created_at: datetime
    executed_at: datetime | None


class RecurringSignalOut(BaseModel):
    """Workflow 3 Direction A signal surfaced into a Weekly Product Pulse."""

    id: str
    canonical_topic: str
    scheme_name: str | None
    intent: str | None
    window_start: datetime
    window_end: datetime
    occurrence_count: int
    question_ids: list[str]
    surfaced_for_pulse: bool
    surfaced_in_pulse_id: str | None


class WeeklyPulseDetailOut(BaseModel):
    """Full Weekly Product Pulse bundle with themes, explainer, and staged MCP actions."""

    id: str
    week_start: datetime
    week_end: datetime
    pulse_markdown: str
    verbatim_quotes: list[dict[str, Any]]
    action_ideas: list[str]
    recurring_signal_ids: list[str]
    surfaced_signals: list[RecurringSignalOut]
    status: str
    created_at: datetime
    themes: list[ReviewThemeOut]
    explainer: CanonicalExplainerSummaryOut | None
    approval_actions: list[StagedApprovalActionOut]


class WeeklyPulseRunOut(WeeklyPulseDetailOut):
    """Response returned when triggering Workflow 1."""

    raw_review_count: int
    unique_review_count: int
    is_sparse: bool


def _to_action_out(action: ApprovalAction) -> StagedApprovalActionOut:
    return StagedApprovalActionOut(
        id=action.id,
        entity_type=action.entity_type,
        entity_id=action.entity_id,
        action_type=action.action_type,
        target_ref=action.target_ref,
        payload_snapshot=dict(action.payload_snapshot or {}),
        content_hash=action.content_hash,
        status=action.status,
        error_message=action.error_message,
        created_at=action.created_at,
        executed_at=action.executed_at,
    )


def _to_theme_out(theme: ReviewTheme) -> ReviewThemeOut:
    return ReviewThemeOut(
        id=theme.id,
        pulse_id=theme.pulse_id,
        theme_name=theme.theme_name,
        review_count=theme.review_count,
        is_top_3=theme.is_top_3,
        confusion_summary=theme.confusion_summary,
        supporting_review_ids=list(theme.supporting_review_ids or []),
    )


def _to_explainer_out(explainer: CanonicalExplainer | None) -> CanonicalExplainerSummaryOut | None:
    if explainer is None:
        return None
    return CanonicalExplainerSummaryOut(
        id=explainer.id,
        pulse_id=explainer.pulse_id,
        title=explainer.title,
        bullets=list(explainer.bullets or []),
        official_links=list(explainer.official_links or []),
        approval_status=explainer.approval_status,
        last_updated=explainer.last_updated,
        reuse_count=explainer.reuse_count,
    )


def _to_signal_out(sig: RecurringQuerySignal) -> RecurringSignalOut:
    return RecurringSignalOut(
        id=sig.id,
        canonical_topic=sig.canonical_topic,
        scheme_name=sig.scheme_name,
        intent=sig.intent,
        window_start=sig.window_start,
        window_end=sig.window_end,
        occurrence_count=sig.occurrence_count,
        question_ids=list(sig.question_ids or []),
        surfaced_for_pulse=sig.surfaced_for_pulse,
        surfaced_in_pulse_id=sig.surfaced_in_pulse_id,
    )


def _load_surfaced_signals(db: Session, signal_ids: list[str]) -> list[RecurringSignalOut]:
    if not signal_ids:
        return []
    rows = db.scalars(
        select(RecurringQuerySignal)
        .where(RecurringQuerySignal.id.in_(signal_ids))
        .order_by(RecurringQuerySignal.occurrence_count.desc())
    ).all()
    return [_to_signal_out(r) for r in rows]


def _build_pulse_detail(db: Session, pulse: WeeklyPulse) -> WeeklyPulseDetailOut:
    explainer = db.scalar(
        select(CanonicalExplainer)
        .where(CanonicalExplainer.pulse_id == pulse.id)
        .order_by(CanonicalExplainer.last_updated.desc())
        .limit(1)
    )
    actions = list(
        db.scalars(
            select(ApprovalAction)
            .where(
                ApprovalAction.entity_type == "pulse",
                ApprovalAction.entity_id == pulse.id,
            )
            .order_by(ApprovalAction.created_at.asc())
        ).all()
    )
    sorted_themes = sorted(
        pulse.themes,
        key=lambda t: (not t.is_top_3, -t.review_count, t.theme_name),
    )
    signal_ids = list(pulse.recurring_signal_ids or [])
    return WeeklyPulseDetailOut(
        id=pulse.id,
        week_start=pulse.week_start,
        week_end=pulse.week_end,
        pulse_markdown=pulse.pulse_markdown,
        verbatim_quotes=[dict(q) for q in (pulse.verbatim_quotes or [])],
        action_ideas=list(pulse.action_ideas or []),
        recurring_signal_ids=signal_ids,
        surfaced_signals=_load_surfaced_signals(db, signal_ids),
        status=pulse.status,
        created_at=pulse.created_at,
        themes=[_to_theme_out(t) for t in sorted_themes],
        explainer=_to_explainer_out(explainer),
        approval_actions=[_to_action_out(a) for a in actions],
    )


@router.post(
    "/api/workflows/weekly-pulse/run",
    response_model=WeeklyPulseRunOut,
    status_code=status.HTTP_201_CREATED,
)
def trigger_weekly_pulse_run(
    payload: WeeklyPulseRunIn | None = None,
    db: Session = Depends(get_db),  # noqa: B008
) -> WeeklyPulseRunOut:
    """Run Workflow 1 autonomously up to the Human Approval Gate."""
    body = payload or WeeklyPulseRunIn()
    try:
        result = run_locked_weekly_pulse(
            db,
            batch_id=body.batch_id,
            week_start=body.week_start,
            week_end=body.week_end,
        )
    except PulseRunConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    signal_ids = list(result.pulse.recurring_signal_ids or [])
    return WeeklyPulseRunOut(
        id=result.pulse.id,
        week_start=result.pulse.week_start,
        week_end=result.pulse.week_end,
        pulse_markdown=result.pulse.pulse_markdown,
        verbatim_quotes=[dict(q) for q in (result.pulse.verbatim_quotes or [])],
        action_ideas=list(result.pulse.action_ideas or []),
        recurring_signal_ids=signal_ids,
        surfaced_signals=_load_surfaced_signals(db, signal_ids),
        status=result.pulse.status,
        created_at=result.pulse.created_at,
        themes=[_to_theme_out(t) for t in result.themes],
        explainer=_to_explainer_out(result.explainer),
        approval_actions=[_to_action_out(a) for a in result.approval_actions],
        raw_review_count=result.raw_review_count,
        unique_review_count=result.unique_review_count,
        is_sparse=result.is_sparse,
    )


@router.get("/api/workflows/signals", response_model=list[RecurringSignalOut])
def list_recurring_signals(
    surfaced_only: bool = Query(default=False),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> list[RecurringSignalOut]:
    """List Workflow 3 Direction A rolling 7-day support topic signals."""
    stmt = select(RecurringQuerySignal).order_by(RecurringQuerySignal.occurrence_count.desc())
    if surfaced_only:
        stmt = stmt.where(RecurringQuerySignal.surfaced_for_pulse.is_(True))
    rows = db.scalars(stmt).all()
    return [_to_signal_out(r) for r in rows]


@router.get("/api/pulses/latest", response_model=WeeklyPulseDetailOut)
def get_latest_pulse(db: Session = Depends(get_db)) -> WeeklyPulseDetailOut:  # noqa: B008
    """Return the most recent Weekly Product Pulse with themes, explainer, and pending actions."""
    stmt = (
        select(WeeklyPulse)
        .options(joinedload(WeeklyPulse.themes))
        .order_by(WeeklyPulse.created_at.desc())
        .limit(1)
    )
    pulse = db.scalars(stmt).unique().first()
    if pulse is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No weekly product pulse has been generated yet.",
        )
    return _build_pulse_detail(db, pulse)


@router.get("/api/pulses", response_model=list[WeeklyPulseDetailOut])
def list_pulses(
    limit: int = Query(default=10, ge=1, le=50),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> list[WeeklyPulseDetailOut]:
    """List recent Weekly Product Pulses."""
    stmt = (
        select(WeeklyPulse)
        .options(joinedload(WeeklyPulse.themes))
        .order_by(WeeklyPulse.created_at.desc())
        .limit(limit)
    )
    pulses = db.scalars(stmt).unique().all()
    return [_build_pulse_detail(db, p) for p in pulses]


@router.get("/api/pulses/{pulse_id}", response_model=WeeklyPulseDetailOut)
def get_pulse_by_id(
    pulse_id: str,
    db: Session = Depends(get_db),  # noqa: B008
) -> WeeklyPulseDetailOut:
    """Fetch a specific Weekly Product Pulse by ID."""
    stmt = (
        select(WeeklyPulse)
        .options(joinedload(WeeklyPulse.themes))
        .where(WeeklyPulse.id == pulse_id)
    )
    pulse = db.scalars(stmt).unique().first()
    if pulse is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pulse not found.")
    return _build_pulse_detail(db, pulse)
