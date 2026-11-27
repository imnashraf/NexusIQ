from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.audit import record_audit_log
from app.db.models import (
    ApprovedCanonicalExplainerChunk,
    CanonicalExplainer,
    SourceRegistry,
)
from app.guardrails.validators import ExplainerValidator, SourceAllowlistValidator
from ingestion.common import deterministic_embedding


class ExplainerLifecycleError(Exception):
    """Base exception for Canonical Explainer approval lifecycle transitions."""


class ExplainerNotFoundError(ExplainerLifecycleError):
    """Raised when the requested Canonical Explainer does not exist."""


class ExplainerConflictError(ExplainerLifecycleError):
    """Raised on invalid approval_status transition."""


class ExplainerValidationError(ExplainerLifecycleError):
    """Raised when an explainer fails deterministic ExplainerValidator checks."""


def _explainer_snapshot(explainer: CanonicalExplainer) -> dict[str, Any]:
    return {
        "id": explainer.id,
        "title": explainer.title,
        "approval_status": explainer.approval_status,
        "needs_reverification": explainer.needs_reverification,
        "reuse_count": explainer.reuse_count,
        "official_links": list(explainer.official_links or []),
    }


def _get_locked_explainer(session: Session, explainer_id: str) -> CanonicalExplainer:
    stmt = select(CanonicalExplainer).where(CanonicalExplainer.id == explainer_id).with_for_update()
    explainer = session.scalar(stmt)
    if explainer is None:
        raise ExplainerNotFoundError(f"Canonical explainer '{explainer_id}' not found.")
    return explainer


def approve_canonical_explainer(
    session: Session,
    explainer_id: str,
    *,
    actor: str = "human_reviewer",
) -> CanonicalExplainer:
    """Approve one Canonical Explainer and index it into approved_canonical_explainer_chunks."""
    explainer = _get_locked_explainer(session, explainer_id)
    if explainer.approval_status in {"approved", "not_applicable"}:
        raise ExplainerConflictError(
            f"Explainer '{explainer_id}' cannot be approved from "
            f"'{explainer.approval_status}' status."
        )

    registered_urls = set(session.scalars(select(SourceRegistry.url)).all())
    allowlist = (
        SourceAllowlistValidator(registered_urls=registered_urls)
        if registered_urls
        else SourceAllowlistValidator()
    )
    validation = ExplainerValidator(allowlist=allowlist).validate(
        bullets=list(explainer.bullets or []),
        official_links=list(explainer.official_links or []),
    )
    if not validation.is_valid:
        raise ExplainerValidationError("; ".join(validation.errors))

    before = _explainer_snapshot(explainer)
    now = datetime.now(UTC)
    explainer.approval_status = "approved"
    explainer.needs_reverification = False
    explainer.approved_at = now
    explainer.approved_by = actor
    explainer.last_updated = now

    # Direction B: Populate Namespace 2 (approved_canonical_explainer_chunks) ONLY on approval.
    session.execute(
        delete(ApprovedCanonicalExplainerChunk).where(
            ApprovedCanonicalExplainerChunk.explainer_id == explainer.id
        )
    )
    chunk_text = " ".join(str(b).strip() for b in (explainer.bullets or []) if str(b).strip())
    embed_input = f"{explainer.title} {chunk_text}".strip()
    session.add(
        ApprovedCanonicalExplainerChunk(
            explainer_id=explainer.id,
            title=explainer.title,
            chunk_text=chunk_text,
            official_links=list(explainer.official_links or []),
            embedding=deterministic_embedding(embed_input),
            last_updated=now,
        )
    )

    record_audit_log(
        session,
        actor=actor,
        event_type="explainer_approved",
        target_table="canonical_explainers",
        target_id=explainer.id,
        before_state=before,
        after_state=_explainer_snapshot(explainer),
    )
    session.commit()
    session.refresh(explainer)
    return explainer


def reject_canonical_explainer(
    session: Session,
    explainer_id: str,
    *,
    actor: str = "human_reviewer",
) -> CanonicalExplainer:
    """Reject a Canonical Explainer and remove any chunks from Namespace 2 immediately."""
    explainer = _get_locked_explainer(session, explainer_id)
    if explainer.approval_status in {"rejected", "not_applicable"}:
        raise ExplainerConflictError(
            f"Explainer '{explainer_id}' is already '{explainer.approval_status}'."
        )

    before = _explainer_snapshot(explainer)
    now = datetime.now(UTC)
    explainer.approval_status = "rejected"
    explainer.last_updated = now

    # WF3-04: Guarantee unapproved/rejected explainers never stay in the RAG index.
    session.execute(
        delete(ApprovedCanonicalExplainerChunk).where(
            ApprovedCanonicalExplainerChunk.explainer_id == explainer.id
        )
    )

    record_audit_log(
        session,
        actor=actor,
        event_type="explainer_rejected",
        target_table="canonical_explainers",
        target_id=explainer.id,
        before_state=before,
        after_state=_explainer_snapshot(explainer),
    )
    session.commit()
    session.refresh(explainer)
    return explainer


def flag_stale_explainers_for_urls(
    session: Session,
    changed_urls: set[str],
    *,
    actor: str = "corpus_refresh_scheduler",
) -> list[str]:
    """Mark approved explainers referencing updated source URLs as needs_reverification (WF3-05)."""
    if not changed_urls:
        return []

    approved = list(
        session.scalars(
            select(CanonicalExplainer).where(CanonicalExplainer.approval_status == "approved")
        ).all()
    )
    flagged_ids: list[str] = []
    for explainer in approved:
        links = set(str(u) for u in (explainer.official_links or []))
        if links & changed_urls and not explainer.needs_reverification:
            before = _explainer_snapshot(explainer)
            explainer.needs_reverification = True
            record_audit_log(
                session,
                actor=actor,
                event_type="explainer_marked_stale",
                target_table="canonical_explainers",
                target_id=explainer.id,
                before_state=before,
                after_state=_explainer_snapshot(explainer),
            )
            flagged_ids.append(explainer.id)

    if flagged_ids:
        session.flush()
    return flagged_ids
