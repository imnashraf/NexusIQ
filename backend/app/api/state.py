from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.audit import hash_state
from app.db.models import (
    ApprovalAction,
    AuditLog,
    CanonicalExplainer,
    InvestorQuestion,
    PlayStoreReview,
    RecurringQuerySignal,
    ResponseDraft,
    ReviewTheme,
    SourceRegistry,
    WeeklyPulse,
)
from app.db.session import get_db

router = APIRouter(prefix="/api/state", tags=["state"])


class StateSnapshotOut(BaseModel):
    """Deterministic, PII-free JSON state snapshot for Section 8.2 diffing."""

    captured_at: datetime
    counts: dict[str, int]
    investor_questions: dict[str, dict[str, Any]]
    response_drafts: dict[str, dict[str, Any]]
    weekly_pulses: dict[str, dict[str, Any]]
    review_themes: dict[str, dict[str, Any]]
    canonical_explainers: dict[str, dict[str, Any]]
    recurring_query_signals: dict[str, dict[str, Any]]
    approval_actions: dict[str, dict[str, Any]]
    audit_logs: list[dict[str, Any]]


@router.get("/snapshot", response_model=StateSnapshotOut)
def get_state_snapshot(db: Session = Depends(get_db)) -> StateSnapshotOut:  # noqa: B008
    """Return a deterministic, PII-free snapshot of workflow queues and approval state."""
    questions = db.scalars(select(InvestorQuestion).order_by(InvestorQuestion.id.asc())).all()
    drafts = db.scalars(select(ResponseDraft).order_by(ResponseDraft.id.asc())).all()
    pulses = db.scalars(select(WeeklyPulse).order_by(WeeklyPulse.id.asc())).all()
    themes = db.scalars(select(ReviewTheme).order_by(ReviewTheme.id.asc())).all()
    explainers = db.scalars(select(CanonicalExplainer).order_by(CanonicalExplainer.id.asc())).all()
    signals = db.scalars(select(RecurringQuerySignal).order_by(RecurringQuerySignal.id.asc())).all()
    actions = db.scalars(select(ApprovalAction).order_by(ApprovalAction.id.asc())).all()
    audits = db.scalars(
        select(AuditLog).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
    ).all()

    reviews_count = int(db.scalar(select(func.count(PlayStoreReview.id))) or 0)
    sources_count = int(db.scalar(select(func.count(SourceRegistry.id))) or 0)

    questions_map: dict[str, dict[str, Any]] = {}
    for q in questions:
        payload: dict[str, Any] = {
            "id": q.id,
            "question_redacted": q.question_redacted,
            "pii_detected": q.pii_detected,
            "intent": q.intent,
            "topic_cluster_id": q.topic_cluster_id,
            "status": q.status,
        }
        payload["state_hash"] = hash_state(payload)
        questions_map[q.id] = payload

    drafts_map: dict[str, dict[str, Any]] = {}
    for d in drafts:
        payload = {
            "id": d.id,
            "question_id": d.question_id,
            "draft_text": d.draft_text,
            "citation_url": d.citation_url,
            "last_updated": d.last_updated,
            "routing_note": d.routing_note,
            "reviewer_flags": list(d.reviewer_flags or []),
            "reused_explainer_id": d.reused_explainer_id,
            "searched_docs": list(d.searched_docs or []),
            "review_status": d.review_status,
        }
        payload["state_hash"] = hash_state(payload)
        drafts_map[d.id] = payload

    pulses_map: dict[str, dict[str, Any]] = {}
    for p in pulses:
        payload = {
            "id": p.id,
            "week_start": p.week_start.isoformat(),
            "week_end": p.week_end.isoformat(),
            "pulse_markdown": p.pulse_markdown,
            "verbatim_quotes": [dict(item) for item in (p.verbatim_quotes or [])],
            "action_ideas": list(p.action_ideas or []),
            "recurring_signal_ids": list(p.recurring_signal_ids or []),
            "status": p.status,
        }
        payload["state_hash"] = hash_state(payload)
        pulses_map[p.id] = payload

    themes_map: dict[str, dict[str, Any]] = {}
    for t in themes:
        payload = {
            "id": t.id,
            "pulse_id": t.pulse_id,
            "theme_name": t.theme_name,
            "review_count": t.review_count,
            "is_top_3": t.is_top_3,
            "confusion_summary": t.confusion_summary,
            "supporting_review_ids": list(t.supporting_review_ids or []),
        }
        payload["state_hash"] = hash_state(payload)
        themes_map[t.id] = payload

    explainers_map: dict[str, dict[str, Any]] = {}
    for e in explainers:
        payload = {
            "id": e.id,
            "pulse_id": e.pulse_id,
            "title": e.title,
            "bullets": list(e.bullets or []),
            "official_links": list(e.official_links or []),
            "approval_status": e.approval_status,
            "needs_reverification": e.needs_reverification,
            "reuse_count": e.reuse_count,
            "approved_by": e.approved_by,
        }
        payload["state_hash"] = hash_state(payload)
        explainers_map[e.id] = payload

    signals_map: dict[str, dict[str, Any]] = {}
    for s in signals:
        payload = {
            "id": s.id,
            "canonical_topic": s.canonical_topic,
            "scheme_name": s.scheme_name,
            "intent": s.intent,
            "occurrence_count": s.occurrence_count,
            "question_ids": list(s.question_ids or []),
            "surfaced_for_pulse": s.surfaced_for_pulse,
            "surfaced_in_pulse_id": s.surfaced_in_pulse_id,
        }
        payload["state_hash"] = hash_state(payload)
        signals_map[s.id] = payload

    actions_map: dict[str, dict[str, Any]] = {}
    for a in actions:
        payload = {
            "id": a.id,
            "entity_type": a.entity_type,
            "entity_id": a.entity_id,
            "action_type": a.action_type,
            "target_ref": a.target_ref,
            "content_hash": a.content_hash,
            "status": a.status,
            "error_message": a.error_message,
            "executed_at": a.executed_at.isoformat() if a.executed_at else None,
        }
        payload["state_hash"] = hash_state(payload)
        actions_map[a.id] = payload

    audits_list = [
        {
            "id": log.id,
            "actor": log.actor,
            "event_type": log.event_type,
            "target_table": log.target_table,
            "target_id": log.target_id,
            "before_state_hash": log.before_state_hash,
            "after_state_hash": log.after_state_hash,
        }
        for log in audits
    ]

    return StateSnapshotOut(
        captured_at=datetime.now(UTC),
        counts={
            "source_registry": sources_count,
            "playstore_reviews": reviews_count,
            "investor_questions": len(questions_map),
            "response_drafts": len(drafts_map),
            "weekly_pulses": len(pulses_map),
            "review_themes": len(themes_map),
            "canonical_explainers": len(explainers_map),
            "recurring_query_signals": len(signals_map),
            "approval_actions": len(actions_map),
            "audit_logs": len(audits_list),
        },
        investor_questions=questions_map,
        response_drafts=drafts_map,
        weekly_pulses=pulses_map,
        review_themes=themes_map,
        canonical_explainers=explainers_map,
        recurring_query_signals=signals_map,
        approval_actions=actions_map,
        audit_logs=audits_list,
    )
