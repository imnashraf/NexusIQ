from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db.audit import hash_state, record_audit_log
from app.db.models import ApprovalAction, CanonicalExplainer, WeeklyPulse
from app.guardrails.pii import redact_pii, scan_and_redact_pii
from app.mcp_gateway.client import McpGatewayProtocol

SUPPORTED_ACTION_TYPES = {"google_doc_append", "gmail_draft"}


class ApprovalGateError(Exception):
    """Base error raised by the single-action approval gate."""


class ApprovalNotFoundError(ApprovalGateError):
    """Raised when the requested approval action ID does not exist."""


class ApprovalConflictError(ApprovalGateError):
    """Raised on invalid state transition or content_hash TOCTOU mismatch."""


class ApprovalValidationError(ApprovalGateError):
    """Raised when an approval payload violates PII or schema invariants."""


def _action_snapshot(action: ApprovalAction) -> dict[str, Any]:
    return {
        "id": action.id,
        "entity_type": action.entity_type,
        "entity_id": action.entity_id,
        "action_type": action.action_type,
        "target_ref": action.target_ref,
        "content_hash": action.content_hash,
        "status": action.status,
        "error_message": action.error_message,
        "executed_at": action.executed_at.isoformat() if action.executed_at else None,
    }


_UUID_SKIP_KEYS = {"pulse_id", "explainer_id", "week_start", "week_end"}


def _scan_payload_for_pii(value: Any, *, key_name: str | None = None) -> bool:
    if key_name in _UUID_SKIP_KEYS:
        return False
    if isinstance(value, str):
        return scan_and_redact_pii(value).has_pii
    if isinstance(value, list):
        return any(_scan_payload_for_pii(item) for item in value)
    if isinstance(value, dict):
        return any(_scan_payload_for_pii(v, key_name=str(k)) for k, v in value.items())
    return False


def _format_explainer_section(explainer: CanonicalExplainer | None) -> str:
    if explainer is None or explainer.approval_status == "not_applicable":
        return "Canonical Explainer: Not applicable for technical-only batch."
    bullets_block = "\n".join(f"- {bullet}" for bullet in (explainer.bullets or []))
    links_block = "\n".join(f"- {link}" for link in (explainer.official_links or []))
    return (
        f"Canonical Explainer: {explainer.title}\n{bullets_block}\nOfficial Sources:\n{links_block}"
    )


def stage_pulse_approval_actions(
    session: Session,
    *,
    pulse: WeeklyPulse,
    explainer: CanonicalExplainer | None,
    settings: Settings | None = None,
) -> list[ApprovalAction]:
    """Stage two independent pending MCP actions (Google Docs append + Gmail draft) for a Pulse."""
    active_settings = settings or get_settings()
    week_label = f"{pulse.week_start.strftime('%Y-%m-%d')} to {pulse.week_end.strftime('%Y-%m-%d')}"
    explainer_text = _format_explainer_section(explainer)
    doc_target = active_settings.GOOGLE_DOC_TARGET_ID.strip() or "nexusiq-weekly-pulse-doc"
    gmail_target = active_settings.GMAIL_DRAFT_RECIPIENT.strip() or "product-growth@groww.in"

    google_doc_payload: dict[str, Any] = {
        "document_id": doc_target,
        "title": f"NexusIQ Weekly Product Pulse ({week_label})",
        "week_start": pulse.week_start.isoformat(),
        "week_end": pulse.week_end.isoformat(),
        "pulse_id": pulse.id,
        "explainer_id": explainer.id if explainer else None,
        "markdown_body": f"{pulse.pulse_markdown}\n\n{explainer_text}".strip(),
    }
    gmail_draft_payload: dict[str, Any] = {
        "to": gmail_target,
        "subject": f"[NexusIQ] Weekly Product Pulse & Canonical Explainer ({week_label})",
        "week_start": pulse.week_start.isoformat(),
        "week_end": pulse.week_end.isoformat(),
        "pulse_id": pulse.id,
        "explainer_id": explainer.id if explainer else None,
        "body_text": (
            f"Weekly Product Pulse ({week_label})\n\n"
            f"{pulse.pulse_markdown}\n\n"
            f"{explainer_text}\n\n"
            "Note: Prepared as draft only pending human approval."
        ).strip(),
    }

    for payload in (google_doc_payload, gmail_draft_payload):
        if _scan_payload_for_pii(payload):
            raise ApprovalValidationError("Refused to stage MCP payload containing PII.")

    doc_action = ApprovalAction(
        entity_type="pulse",
        entity_id=pulse.id,
        action_type="google_doc_append",
        target_ref=doc_target,
        payload_snapshot=google_doc_payload,
        content_hash=hash_state(google_doc_payload),
        status="pending",
    )
    gmail_action = ApprovalAction(
        entity_type="pulse",
        entity_id=pulse.id,
        action_type="gmail_draft",
        target_ref=gmail_target,
        payload_snapshot=gmail_draft_payload,
        content_hash=hash_state(gmail_draft_payload),
        status="pending",
    )
    session.add(doc_action)
    session.add(gmail_action)
    session.flush()

    for staged in (doc_action, gmail_action):
        record_audit_log(
            session,
            actor="workflow_1_pulse",
            event_type="approval_action_staged",
            target_table="approval_actions",
            target_id=staged.id,
            before_state=None,
            after_state=_action_snapshot(staged),
        )
    return [doc_action, gmail_action]


def _get_locked_action(session: Session, action_id: str) -> ApprovalAction:
    stmt = select(ApprovalAction).where(ApprovalAction.id == action_id).with_for_update()
    action = session.scalar(stmt)
    if action is None:
        raise ApprovalNotFoundError(f"Approval action '{action_id}' not found.")
    return action


def edit_single_approval_action(
    session: Session,
    action_id: str,
    *,
    target_ref: str | None = None,
    payload_snapshot: dict[str, Any] | None = None,
    actor: str = "human_reviewer",
) -> ApprovalAction:
    """Edit one pending approval action in isolation and recompute its content_hash."""
    action = _get_locked_action(session, action_id)
    if action.status != "pending":
        raise ApprovalConflictError(f"Cannot edit approval action in '{action.status}' status.")

    next_target = target_ref.strip() if target_ref is not None else action.target_ref
    if not next_target:
        raise ApprovalValidationError("target_ref cannot be empty.")

    next_payload = (
        dict(payload_snapshot) if payload_snapshot is not None else dict(action.payload_snapshot)
    )
    if _scan_payload_for_pii(next_target) or _scan_payload_for_pii(next_payload):
        raise ApprovalValidationError("Edited approval payload contains sensitive PII.")

    before = _action_snapshot(action)
    action.target_ref = next_target
    action.payload_snapshot = next_payload
    action.content_hash = hash_state(next_payload)

    record_audit_log(
        session,
        actor=actor,
        event_type="approval_action_edited",
        target_table="approval_actions",
        target_id=action.id,
        before_state=before,
        after_state=_action_snapshot(action),
    )
    session.commit()
    session.refresh(action)
    return action


def execute_single_approval_action(
    session: Session,
    action_id: str,
    *,
    mcp_gateway: McpGatewayProtocol,
    expected_content_hash: str | None = None,
    allow_failed_retry: bool = False,
    actor: str = "human_reviewer",
) -> ApprovalAction:
    """Verify pending status + content_hash and execute ONLY this single MCP action."""
    action = _get_locked_action(session, action_id)
    allowed_statuses = {"pending", "failed"} if allow_failed_retry else {"pending"}
    if action.status not in allowed_statuses:
        raise ApprovalConflictError(
            f"Approval action '{action_id}' is in '{action.status}' status and cannot execute."
        )

    if action.action_type not in SUPPORTED_ACTION_TYPES:
        raise ApprovalConflictError(f"Unsupported MCP action_type '{action.action_type}'.")

    computed_hash = hash_state(action.payload_snapshot)
    if computed_hash != action.content_hash:
        raise ApprovalConflictError("Stored payload integrity check failed: content_hash mismatch.")
    if expected_content_hash is not None and expected_content_hash != action.content_hash:
        raise ApprovalConflictError(
            "Stale preview mismatch: displayed content_hash does not match current action."
        )

    if _scan_payload_for_pii(action.target_ref) or _scan_payload_for_pii(action.payload_snapshot):
        raise ApprovalValidationError("Refused execution: approval payload contains PII.")

    before = _action_snapshot(action)
    action.status = "executing"
    session.flush()

    if action.action_type == "google_doc_append":
        result = mcp_gateway.append_google_doc(action.target_ref, dict(action.payload_snapshot))
    else:
        result = mcp_gateway.create_gmail_draft(action.target_ref, dict(action.payload_snapshot))

    if result.ok:
        action.status = "executed"
        action.executed_at = datetime.now(UTC)
        action.error_message = None
        event_type = "approval_action_executed"
    else:
        action.status = "failed"
        action.error_message = redact_pii(result.error or "MCP execution failed.")[:500]
        event_type = "approval_action_failed"

    record_audit_log(
        session,
        actor=actor,
        event_type=event_type,
        target_table="approval_actions",
        target_id=action.id,
        before_state=before,
        after_state=_action_snapshot(action),
    )
    session.commit()
    session.refresh(action)
    return action


def reject_single_approval_action(
    session: Session,
    action_id: str,
    *,
    actor: str = "human_reviewer",
) -> ApprovalAction:
    """Reject one approval action with zero MCP execution and zero sibling mutation."""
    action = _get_locked_action(session, action_id)
    if action.status not in {"pending", "failed"}:
        raise ApprovalConflictError(f"Approval action '{action_id}' is already '{action.status}'.")

    before = _action_snapshot(action)
    action.status = "rejected"
    record_audit_log(
        session,
        actor=actor,
        event_type="approval_action_rejected",
        target_table="approval_actions",
        target_id=action.id,
        before_state=before,
        after_state=_action_snapshot(action),
    )
    session.commit()
    session.refresh(action)
    return action
