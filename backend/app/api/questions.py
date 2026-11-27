from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.db.models import InvestorQuestion, ResponseDraft
from app.db.session import get_db
from app.workflows.support_loop import run_support_workflow

router = APIRouter(prefix="/api/questions", tags=["questions"])


class QuestionSubmitIn(BaseModel):
    """Incoming retail investor question payload."""

    question: str = Field(..., min_length=3, max_length=2000)


class ResponseDraftOut(BaseModel):
    """Typed representation of a staged compliance-checked response draft."""

    id: str
    question_id: str
    draft_text: str
    citation_url: str | None
    last_updated: str
    routing_note: str
    reviewer_flags: list[str]
    reused_explainer_id: str | None
    searched_docs: list[str]
    review_status: str
    updated_at: datetime


class InvestorQuestionOut(BaseModel):
    """Typed representation of an investor question paired with its review draft."""

    id: str
    question_redacted: str
    pii_detected: bool
    intent: str | None
    received_at: datetime
    status: str
    draft: ResponseDraftOut | None


def _to_question_out(question: InvestorQuestion) -> InvestorQuestionOut:
    draft_out: ResponseDraftOut | None = None
    if question.draft is not None:
        draft: ResponseDraft = question.draft
        draft_out = ResponseDraftOut(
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
    return InvestorQuestionOut(
        id=question.id,
        question_redacted=question.question_redacted,
        pii_detected=question.pii_detected,
        intent=question.intent,
        received_at=question.received_at,
        status=question.status,
        draft=draft_out,
    )


@router.post("", response_model=InvestorQuestionOut, status_code=status.HTTP_201_CREATED)
def submit_investor_question(
    payload: QuestionSubmitIn,
    db: Session = Depends(get_db),  # noqa: B008
) -> InvestorQuestionOut:
    """Process an incoming investor question through Workflow 2 and stage a human-review draft."""
    try:
        question_row, _draft_row = run_support_workflow(db, payload.question)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return _to_question_out(question_row)


@router.get("", response_model=list[InvestorQuestionOut])
def list_investor_questions(
    review_status: str | None = Query(default=None),  # noqa: B008
    limit: int = Query(default=50, ge=1, le=200),  # noqa: B008
    offset: int = Query(default=0, ge=0),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> list[InvestorQuestionOut]:
    """List investor questions and their generated drafts for the Reviewer Queue UI."""
    stmt = (
        select(InvestorQuestion)
        .options(joinedload(InvestorQuestion.draft))
        .order_by(InvestorQuestion.received_at.desc())
    )
    if review_status:
        stmt = stmt.join(InvestorQuestion.draft).where(ResponseDraft.review_status == review_status)
    rows = db.scalars(stmt.offset(offset).limit(limit)).unique().all()
    return [_to_question_out(row) for row in rows]
