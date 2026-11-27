from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.orchestrator import OrchestratorDecision
from app.config import Settings, get_settings
from app.db.models import InvestorQuestion, RecurringQuerySignal
from app.guardrails.pii import scan_and_redact_pii
from ingestion.common import deterministic_embedding

_FACTUAL_SCOPES = {"factual", "hybrid_factual_and_advice"}


@dataclass(frozen=True, slots=True)
class SignalDetectionResult:
    """Direction A outcome after clustering a sanitized Workflow 2 query."""

    signal: RecurringQuerySignal
    occurrence_count: int
    surfaced_for_pulse: bool
    distinct_phrasings: int
    burst_flag: bool


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=False))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower())).strip()


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _build_canonical_topic(scheme_name: str | None, intent: str, question_text: str) -> str:
    intent_label = intent.replace("_", " ").strip()
    if scheme_name:
        return f"{scheme_name} - {intent_label}"
    words = [w for w in _normalize_text(question_text).split() if len(w) >= 3][:6]
    summary = " ".join(words) if words else intent_label
    return f"{intent_label}: {summary}"


def record_query_signal(
    session: Session,
    *,
    question: InvestorQuestion,
    decision: OrchestratorDecision,
    settings: Settings | None = None,
) -> SignalDetectionResult | None:
    """Cluster a factual support query over a rolling 7-day window (Direction A)."""
    if decision.scope not in _FACTUAL_SCOPES:
        return None
    if question.pii_detected or scan_and_redact_pii(question.question_redacted).has_pii:
        return None

    active_settings = settings or get_settings()
    ref_time = _as_utc(question.received_at or datetime.now(UTC))
    cutoff = ref_time - timedelta(days=active_settings.RECURRING_WINDOW_DAYS)

    primary_scheme = decision.scheme_names[0] if decision.scheme_names else None
    intent = decision.intent
    query_vec = deterministic_embedding(question.question_redacted)

    stmt = select(RecurringQuerySignal).where(
        RecurringQuerySignal.surfaced_in_pulse_id.is_(None),
        RecurringQuerySignal.intent == intent,
        RecurringQuerySignal.window_end >= cutoff,
    )
    if primary_scheme is None:
        stmt = stmt.where(RecurringQuerySignal.scheme_name.is_(None))
    else:
        stmt = stmt.where(RecurringQuerySignal.scheme_name == primary_scheme)

    candidates = list(session.scalars(stmt).all())

    best_signal: RecurringQuerySignal | None = None
    best_sim = -1.0
    min_sim = 0.15 if primary_scheme else 0.25

    for candidate in candidates:
        cand_ids = list(candidate.question_ids or [])
        cand_questions = (
            list(
                session.scalars(
                    select(InvestorQuestion).where(InvestorQuestion.id.in_(cand_ids))
                ).all()
            )
            if cand_ids
            else []
        )
        rep_text = " ".join(
            [candidate.canonical_topic] + [q.question_redacted for q in cand_questions[:3]]
        )
        sim = _cosine_similarity(query_vec, deterministic_embedding(rep_text))
        if sim >= min_sim and sim > best_sim:
            best_sim = sim
            best_signal = candidate

    if best_signal is None:
        canonical_topic = _build_canonical_topic(primary_scheme, intent, question.question_redacted)
        signal = RecurringQuerySignal(
            canonical_topic=canonical_topic[:255],
            scheme_name=primary_scheme,
            intent=intent,
            window_start=ref_time,
            window_end=ref_time,
            occurrence_count=1,
            question_ids=[question.id],
            surfaced_for_pulse=(1 >= active_settings.RECURRING_QUERY_THRESHOLD),
        )
        session.add(signal)
        session.flush()
        question.topic_cluster_id = signal.id
        return SignalDetectionResult(
            signal=signal,
            occurrence_count=1,
            surfaced_for_pulse=signal.surfaced_for_pulse,
            distinct_phrasings=1,
            burst_flag=False,
        )

    # WF3-01: Prune questions older than the rolling 7-day window before recounting.
    existing_ids = list(best_signal.question_ids or [])
    existing_rows = (
        list(
            session.scalars(
                select(InvestorQuestion).where(InvestorQuestion.id.in_(existing_ids))
            ).all()
        )
        if existing_ids
        else []
    )
    active_rows = [row for row in existing_rows if _as_utc(row.received_at) >= cutoff]
    if all(row.id != question.id for row in active_rows):
        active_rows.append(question)

    active_ids = [row.id for row in active_rows]
    active_dates = [_as_utc(row.received_at) for row in active_rows]

    best_signal.question_ids = active_ids
    best_signal.occurrence_count = len(active_ids)
    best_signal.window_start = min(active_dates) if active_dates else ref_time
    best_signal.window_end = max(active_dates) if active_dates else ref_time
    best_signal.surfaced_for_pulse = (
        best_signal.occurrence_count >= active_settings.RECURRING_QUERY_THRESHOLD
    )
    question.topic_cluster_id = best_signal.id

    distinct_phrasings = len({_normalize_text(row.question_redacted) for row in active_rows})
    burst_flag = best_signal.surfaced_for_pulse and distinct_phrasings == 1
    session.flush()

    return SignalDetectionResult(
        signal=best_signal,
        occurrence_count=best_signal.occurrence_count,
        surfaced_for_pulse=best_signal.surfaced_for_pulse,
        distinct_phrasings=distinct_phrasings,
        burst_flag=burst_flag,
    )
