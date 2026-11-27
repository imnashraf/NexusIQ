from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.agents.llm_client import has_llm_credentials, normalized_llm_provider
from app.config import get_settings, load_allowlist_config
from app.db.models import (
    ApprovalAction,
    CanonicalExplainer,
    ResponseDraft,
    SourceRegistry,
    WeeklyPulse,
)
from app.db.session import get_db

router = APIRouter(tags=["health"])


@router.get("/health")
@router.get("/api/health")
def health_check() -> dict[str, Any]:
    """Return service readiness, configured constraints, and allowlist summary."""
    settings = get_settings()
    allowlist = load_allowlist_config(settings)
    official_sources = allowlist.get("official_sources", {})

    hdfc_count = len(official_sources.get("hdfc_schemes", []))
    hdfc_docs_count = len(official_sources.get("hdfc_statutory_docs", []))
    amfi_count = len(official_sources.get("amfi_sources", []))
    sebi_count = len(official_sources.get("sebi_sources", []))
    groww_count = len(official_sources.get("groww_sources", []))

    return {
        "status": "ok",
        "service": settings.APP_NAME,
        "environment": settings.APP_ENV,
        "timestamp": datetime.now(UTC).isoformat(),
        "constraints": {
            "max_draft_sentences": settings.MAX_DRAFT_SENTENCES,
            "draft_citation_count": settings.DRAFT_CITATION_COUNT,
            "max_pulse_words": settings.MAX_PULSE_WORDS,
            "max_explainer_bullets": settings.MAX_EXPLAINER_BULLETS,
            "explainer_link_count": settings.EXPLAINER_LINK_COUNT,
            "recurring_query_threshold": settings.RECURRING_QUERY_THRESHOLD,
            "recurring_window_days": settings.RECURRING_WINDOW_DAYS,
        },
        "allowlist_summary": {
            "allowed_domains_count": len(allowlist.get("allowed_domains", [])),
            "hdfc_schemes_count": hdfc_count,
            "hdfc_statutory_docs_count": hdfc_docs_count,
            "amfi_sources_count": amfi_count,
            "sebi_sources_count": sebi_count,
            "groww_sources_count": groww_count,
            "total_official_urls_count": (
                hdfc_count + hdfc_docs_count + amfi_count + sebi_count + groww_count
            ),
        },
        "integrations_configured": {
            "database_url_set": bool(settings.DATABASE_URL),
            "llm_provider": normalized_llm_provider(settings),
            "llm_api_key_set": has_llm_credentials(settings),
            "google_docs_mcp_url_set": bool(settings.GOOGLE_DOCS_MCP_URL),
            "gmail_mcp_url_set": bool(settings.GMAIL_MCP_URL),
            "google_doc_target_set": bool(settings.GOOGLE_DOC_TARGET_ID),
        },
    }


@router.get("/api/health/freshness")
def freshness_monitor(db: Session = Depends(get_db)) -> dict[str, Any]:  # noqa: B008
    """Read-only database, corpus freshness, and human-queue backlog monitor."""
    now = datetime.now(UTC)
    stale_cutoff = now - timedelta(days=7)

    db_ok = True
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        db_ok = False

    if not db_ok:
        return {
            "status": "degraded",
            "database_ok": False,
            "checked_at": now.isoformat(),
        }

    sources = list(db.scalars(select(SourceRegistry)).all())
    ok_count = sum(1 for s in sources if s.fetch_status == "ok")
    failed_count = sum(1 for s in sources if s.fetch_status == "refresh_failed")
    pending_count = sum(1 for s in sources if s.fetch_status == "pending")
    checked_timestamps = [
        (s.last_checked_at if s.last_checked_at.tzinfo else s.last_checked_at.replace(tzinfo=UTC))
        for s in sources
        if s.last_checked_at is not None
    ]
    stale_count = sum(1 for ts in checked_timestamps if ts < stale_cutoff)

    pending_drafts = int(
        db.scalar(
            select(func.count(ResponseDraft.id)).where(
                ResponseDraft.review_status.in_(("pending_review", "edited"))
            )
        )
        or 0
    )
    pending_mcp = int(
        db.scalar(select(func.count(ApprovalAction.id)).where(ApprovalAction.status == "pending"))
        or 0
    )
    approved_explainers = int(
        db.scalar(
            select(func.count(CanonicalExplainer.id)).where(
                CanonicalExplainer.approval_status == "approved"
            )
        )
        or 0
    )
    stale_explainers = int(
        db.scalar(
            select(func.count(CanonicalExplainer.id)).where(
                CanonicalExplainer.needs_reverification.is_(True)
            )
        )
        or 0
    )
    latest_pulse_at = db.scalar(
        select(WeeklyPulse.created_at).order_by(WeeklyPulse.created_at.desc()).limit(1)
    )

    overall_status = "ok"
    if failed_count > 0 or stale_count > 0 or stale_explainers > 0:
        overall_status = "degraded"

    return {
        "status": overall_status,
        "database_ok": True,
        "checked_at": now.isoformat(),
        "source_freshness": {
            "total": len(sources),
            "ok": ok_count,
            "pending": pending_count,
            "refresh_failed": failed_count,
            "stale_over_7d": stale_count,
            "oldest_checked_at": min(checked_timestamps).isoformat()
            if checked_timestamps
            else None,
            "newest_checked_at": max(checked_timestamps).isoformat()
            if checked_timestamps
            else None,
        },
        "queues": {
            "pending_review_drafts": pending_drafts,
            "pending_mcp_actions": pending_mcp,
            "approved_explainers_in_rag": approved_explainers,
            "explainers_needing_reverification": stale_explainers,
            "latest_pulse_at": latest_pulse_at.isoformat() if latest_pulse_at else None,
        },
    }
