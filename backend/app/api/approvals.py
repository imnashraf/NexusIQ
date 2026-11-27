from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.workflows import StagedApprovalActionOut, _to_action_out
from app.db.models import ApprovalAction
from app.db.session import get_db
from app.mcp_gateway.client import McpGatewayProtocol, get_mcp_gateway
from app.mcp_gateway.gate import (
    ApprovalConflictError,
    ApprovalNotFoundError,
    ApprovalValidationError,
    edit_single_approval_action,
    execute_single_approval_action,
    reject_single_approval_action,
)

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


class ApprovalDecisionIn(BaseModel):
    """Optional content_hash verification payload preventing stale UI TOCTOU approvals."""

    content_hash: str | None = None


class ApprovalEditIn(BaseModel):
    """Single-action edit payload for pending MCP approval items."""

    target_ref: str | None = None
    payload_snapshot: dict[str, Any] | None = None


@router.get("/pending", response_model=list[StagedApprovalActionOut])
def list_pending_approvals(
    db: Session = Depends(get_db),  # noqa: B008
) -> list[StagedApprovalActionOut]:
    """List all pending external MCP actions awaiting individual human approval."""
    rows = db.scalars(
        select(ApprovalAction)
        .where(ApprovalAction.status == "pending")
        .order_by(ApprovalAction.created_at.desc())
    ).all()
    return [_to_action_out(row) for row in rows]


@router.get("", response_model=list[StagedApprovalActionOut])
def list_approvals(
    action_status: str | None = Query(default=None, alias="status"),  # noqa: B008
    limit: int = Query(default=50, ge=1, le=200),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> list[StagedApprovalActionOut]:
    """List approval actions optionally filtered by status."""
    stmt = select(ApprovalAction).order_by(ApprovalAction.created_at.desc()).limit(limit)
    if action_status:
        stmt = stmt.where(ApprovalAction.status == action_status)
    rows = db.scalars(stmt).all()
    return [_to_action_out(row) for row in rows]


@router.patch("/{action_id}", response_model=StagedApprovalActionOut)
def edit_approval_action(
    action_id: str,
    payload: ApprovalEditIn,
    request: Request,
    db: Session = Depends(get_db),  # noqa: B008
) -> StagedApprovalActionOut:
    """Edit one pending approval action in isolation and update its content_hash."""
    if getattr(request.state, "pii_detected", False):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Edited approval payload contains sensitive PII and was rejected.",
        )
    try:
        updated = edit_single_approval_action(
            db,
            action_id,
            target_ref=payload.target_ref,
            payload_snapshot=payload.payload_snapshot,
        )
    except ApprovalNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ApprovalConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ApprovalValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return _to_action_out(updated)


@router.post("/{action_id}/approve", response_model=StagedApprovalActionOut)
def approve_mcp_action(
    action_id: str,
    payload: ApprovalDecisionIn | None = None,
    db: Session = Depends(get_db),  # noqa: B008
    mcp_gateway: McpGatewayProtocol = Depends(get_mcp_gateway),  # noqa: B008
) -> StagedApprovalActionOut:
    """Approve and execute ONLY the targeted MCP action after hash and status verification."""
    try:
        updated = execute_single_approval_action(
            db,
            action_id,
            mcp_gateway=mcp_gateway,
            expected_content_hash=payload.content_hash if payload else None,
            allow_failed_retry=False,
        )
    except ApprovalNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ApprovalConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ApprovalValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return _to_action_out(updated)


@router.post("/{action_id}/retry", response_model=StagedApprovalActionOut)
def retry_failed_mcp_action(
    action_id: str,
    payload: ApprovalDecisionIn | None = None,
    db: Session = Depends(get_db),  # noqa: B008
    mcp_gateway: McpGatewayProtocol = Depends(get_mcp_gateway),  # noqa: B008
) -> StagedApprovalActionOut:
    """Safely retry a single previously failed MCP action without affecting siblings."""
    try:
        updated = execute_single_approval_action(
            db,
            action_id,
            mcp_gateway=mcp_gateway,
            expected_content_hash=payload.content_hash if payload else None,
            allow_failed_retry=True,
        )
    except ApprovalNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ApprovalConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ApprovalValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return _to_action_out(updated)


@router.post("/{action_id}/reject", response_model=StagedApprovalActionOut)
def reject_mcp_action(
    action_id: str,
    db: Session = Depends(get_db),  # noqa: B008
) -> StagedApprovalActionOut:
    """Reject a single approval action with zero MCP calls."""
    try:
        updated = reject_single_approval_action(db, action_id)
    except ApprovalNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ApprovalConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return _to_action_out(updated)
