from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings, load_allowlist_config
from app.db.models import SourceRegistry
from app.guardrails.validators import SourceAllowlistValidator
from ingestion.amfi_sebi_ingestor import ingest_amfi_or_sebi_source
from ingestion.common import create_official_http_client
from ingestion.groww_ingestor import ingest_groww_source
from ingestion.hdfc_ingestor import ingest_hdfc_source


@dataclass(frozen=True, slots=True)
class CorpusRefreshSummary:
    """Outcome summary across all allowlisted official sources."""

    total_sources: int
    succeeded: int
    failed: int


def sync_allowlist_registry(
    session: Session, settings: Settings | None = None
) -> list[SourceRegistry]:
    """Ensure all allowlist.yaml official entries exist in source_registry."""
    config = load_allowlist_config(settings or get_settings())
    official = config.get("official_sources", {})
    rows: list[SourceRegistry] = []

    groups: tuple[tuple[str, str], ...] = (
        ("hdfc_schemes", "AMC"),
        ("hdfc_statutory_docs", "AMC"),
        ("amfi_sources", "AMFI"),
        ("sebi_sources", "SEBI"),
        ("groww_sources", "Groww"),
    )
    for group_key, default_publisher in groups:
        for entry in official.get(group_key, []):
            url = str(entry["url"])
            existing = session.scalar(select(SourceRegistry).where(SourceRegistry.url == url))
            if existing is None:
                existing = SourceRegistry(
                    url=url,
                    publisher=str(entry.get("publisher", default_publisher)),
                    scheme_name=entry.get("scheme_name"),
                    doc_type=str((entry.get("doc_types") or ["scheme_page"])[0]),
                    fetch_status="pending",
                    extracted_claims=[],
                )
                session.add(existing)
                session.flush()
            rows.append(existing)
    return rows


def refresh_official_corpus(
    session: Session,
    *,
    settings: Settings | None = None,
    client: httpx.Client | None = None,
) -> CorpusRefreshSummary:
    """Refresh and index all official sources from config/allowlist.yaml."""
    active_settings = settings or get_settings()
    config = load_allowlist_config(active_settings)
    allowlist = SourceAllowlistValidator(settings=active_settings)
    official: dict[str, list[dict[str, Any]]] = config.get("official_sources", {})

    owns_client = client is None
    active_client = client or create_official_http_client()
    results: list[SourceRegistry] = []
    try:
        for entry in official.get("hdfc_schemes", []):
            results.append(
                ingest_hdfc_source(session, entry, client=active_client, allowlist=allowlist)
            )
        for entry in official.get("hdfc_statutory_docs", []):
            results.append(
                ingest_hdfc_source(session, entry, client=active_client, allowlist=allowlist)
            )
        for entry in official.get("groww_sources", []):
            results.append(
                ingest_groww_source(session, entry, client=active_client, allowlist=allowlist)
            )
        for entry in official.get("amfi_sources", []):
            results.append(
                ingest_amfi_or_sebi_source(
                    session, entry, publisher="AMFI", client=active_client, allowlist=allowlist
                )
            )
        for entry in official.get("sebi_sources", []):
            results.append(
                ingest_amfi_or_sebi_source(
                    session, entry, publisher="SEBI", client=active_client, allowlist=allowlist
                )
            )
    finally:
        if owns_client:
            active_client.close()

    session.commit()
    succeeded = sum(1 for row in results if row.fetch_status == "ok")
    failed = len(results) - succeeded
    return CorpusRefreshSummary(total_sources=len(results), succeeded=succeeded, failed=failed)
