from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CanonicalExplainer
from app.db.session import get_db
from app.workflows.explainer_promoter import (
    ExplainerConflictError,
    ExplainerNotFoundError,
    ExplainerValidationError,
    approve_canonical_explainer,
    reject_canonical_explainer,
)

router = APIRouter(prefix="/api/explainers", tags=["explainers"])


class ExplainerApprovalIn(BaseModel):
    """Optional reviewer identity payload when approving or rejecting an explainer."""

    actor: str = "human_reviewer"


class CanonicalExplainerOut(BaseModel):
    """Typed Canonical Explainer record with active Agentic RAG index status."""

    id: str
    pulse_id: str | None
    title: str
    bullets: list[str]
    official_links: list[str]
    approval_status: str
    needs_reverification: bool
    last_updated: datetime
    reuse_count: int
    approved_at: datetime | None
    approved_by: str | None
    is_active_in_rag: bool


def _to_explainer_out(row: CanonicalExplainer) -> CanonicalExplainerOut:
    return CanonicalExplainerOut(
        id=row.id,
        pulse_id=row.pulse_id,
        title=row.title,
        bullets=list(row.bullets or []),
        official_links=list(row.official_links or []),
        approval_status=row.approval_status,
        needs_reverification=row.needs_reverification,
        last_updated=row.last_updated,
        reuse_count=row.reuse_count,
        approved_at=row.approved_at,
        approved_by=row.approved_by,
        is_active_in_rag=(row.approval_status == "approved"),
    )


@router.get("", response_model=list[CanonicalExplainerOut])
def list_explainers(
    approval_status: str | None = Query(default=None),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> list[CanonicalExplainerOut]:
    """List Canonical Explainers for the Repository UI and RAG status inspection."""
    stmt = select(CanonicalExplainer).order_by(CanonicalExplainer.last_updated.desc())
    if approval_status:
        stmt = stmt.where(CanonicalExplainer.approval_status == approval_status)
    rows = db.scalars(stmt).all()
    return [_to_explainer_out(row) for row in rows]


@router.get("/{explainer_id}", response_model=CanonicalExplainerOut)
def get_explainer(
    explainer_id: str,
    db: Session = Depends(get_db),  # noqa: B008
) -> CanonicalExplainerOut:
    """Fetch a single Canonical Explainer by ID."""
    row = db.get(CanonicalExplainer, explainer_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Canonical explainer not found.",
        )
    return _to_explainer_out(row)


@router.post("/{explainer_id}/approve", response_model=CanonicalExplainerOut)
def approve_explainer(
    explainer_id: str,
    payload: ExplainerApprovalIn | None = None,
    db: Session = Depends(get_db),  # noqa: B008
) -> CanonicalExplainerOut:
    """Approve a Canonical Explainer and promote it into Namespace 2 for Agentic RAG reuse."""
    actor = payload.actor if payload and payload.actor.strip() else "human_reviewer"
    try:
        updated = approve_canonical_explainer(db, explainer_id, actor=actor)
    except ExplainerNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ExplainerConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ExplainerValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return _to_explainer_out(updated)


@router.post("/{explainer_id}/reject", response_model=CanonicalExplainerOut)
def reject_explainer(
    explainer_id: str,
    payload: ExplainerApprovalIn | None = None,
    db: Session = Depends(get_db),  # noqa: B008
) -> CanonicalExplainerOut:
    """Reject a Canonical Explainer and exclude it from Namespace 2 immediately."""
    actor = payload.actor if payload and payload.actor.strip() else "human_reviewer"
    try:
        updated = reject_canonical_explainer(db, explainer_id, actor=actor)
    except ExplainerNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ExplainerConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return _to_explainer_out(updated)
