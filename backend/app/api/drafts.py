from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.questions import ResponseDraftOut
from app.db.audit import record_audit_log
from app.db.models import ResponseDraft
from app.db.session import get_db
from app.guardrails.pii import scan_and_redact_pii
from app.guardrails.validators import DraftValidator

router = APIRouter(prefix="/api/drafts", tags=["drafts"])

_EDITABLE_STATUSES = {"pending_review", "edited"}


class DraftEditIn(BaseModel):
    """Single-draft edit payload validated against DraftValidator."""

    draft_text: str = Field(..., min_length=1, max_length=1500)
    citation_url: str | None = None
    routing_note: str | None = None


def _draft_snapshot(draft: ResponseDraft) -> dict[str, Any]:
    return {
        "id": draft.id,
        "draft_text": draft.draft_text,
        "citation_url": draft.citation_url,
        "last_updated": draft.last_updated,
        "routing_note": draft.routing_note,
        "review_status": draft.review_status,
    }


def _to_draft_out(draft: ResponseDraft) -> ResponseDraftOut:
    return ResponseDraftOut(
        id=draft.id,
        question_id=draft.question_id,
        draft_text=draft.draft_text,
        citation_url=draft.citation_url,
        last_updated=draft.last_updated,
        routing_note=draft.routing_note,
        reviewer_flags=list(draft.reviewer_flags or []),
        reused_explainer_id=draft.reused_explainer_id,
        searched_docs=list(draft.searched_docs or []),
        review_status=draft.review_status,
        updated_at=draft.updated_at,
    )


def _get_locked_draft(db: Session, draft_id: str) -> ResponseDraft:
    stmt = select(ResponseDraft).where(ResponseDraft.id == draft_id).with_for_update()
    draft = db.scalar(stmt)
    if draft is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found.")
    return draft


@router.patch("/{draft_id}", response_model=ResponseDraftOut)
def edit_draft(
    draft_id: str,
    payload: DraftEditIn,
    db: Session = Depends(get_db),  # noqa: B008
) -> ResponseDraftOut:
    """Edit one response draft in an isolated single-row transaction."""
    if scan_and_redact_pii(payload.draft_text).has_pii:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Edited draft contains sensitive PII and was rejected.",
        )

    draft = _get_locked_draft(db, draft_id)
    if draft.review_status not in _EDITABLE_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot edit draft in '{draft.review_status}' status.",
        )

    next_citation = payload.citation_url if payload.citation_url is not None else draft.citation_url
    next_routing = payload.routing_note if payload.routing_note is not None else draft.routing_note
    next_updated = f"Last updated: {datetime.now(UTC).strftime('%Y-%m-%d')}"

    validation = DraftValidator().validate(
        draft_text=payload.draft_text,
        citation_url=next_citation,
        last_updated=next_updated,
        routing_note=next_routing,
        require_citation=bool(next_citation),
    )
    if not validation.is_valid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="; ".join(validation.errors),
        )

    before = _draft_snapshot(draft)
    draft.draft_text = payload.draft_text.strip()
    draft.citation_url = next_citation
    draft.routing_note = next_routing
    draft.last_updated = next_updated
    draft.review_status = "edited"
    draft.updated_at = datetime.now(UTC)

    record_audit_log(
        db,
        actor="human_reviewer",
        event_type="draft_edited",
        target_table="response_drafts",
        target_id=draft.id,
        before_state=before,
        after_state=_draft_snapshot(draft),
    )
    db.commit()
    db.refresh(draft)
    return _to_draft_out(draft)


def _transition_draft_status(
    db: Session,
    draft_id: str,
    *,
    target_status: str,
    event_type: str,
) -> ResponseDraftOut:
    draft = _get_locked_draft(db, draft_id)
    if draft.review_status not in _EDITABLE_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Draft is already '{draft.review_status}'.",
        )
    before = _draft_snapshot(draft)
    draft.review_status = target_status
    draft.updated_at = datetime.now(UTC)
    record_audit_log(
        db,
        actor="human_reviewer",
        event_type=event_type,
        target_table="response_drafts",
        target_id=draft.id,
        before_state=before,
        after_state=_draft_snapshot(draft),
    )
    db.commit()
    db.refresh(draft)
    return _to_draft_out(draft)


@router.post("/{draft_id}/approve", response_model=ResponseDraftOut)
def approve_draft(draft_id: str, db: Session = Depends(get_db)) -> ResponseDraftOut:  # noqa: B008
    """Approve one response draft for reviewer use (never auto-sent externally)."""
    return _transition_draft_status(
        db, draft_id, target_status="approved", event_type="draft_approved"
    )


@router.post("/{draft_id}/reject", response_model=ResponseDraftOut)
def reject_draft(draft_id: str, db: Session = Depends(get_db)) -> ResponseDraftOut:  # noqa: B008
    """Reject one response draft without mutating sibling queue items."""
    return _transition_draft_status(
        db, draft_id, target_status="rejected", event_type="draft_rejected"
    )
