from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import OfficialCorpusChunk, SourceRegistry
from app.db.session import get_db
from ingestion.corpus_runner import refresh_official_corpus, sync_allowlist_registry

router = APIRouter(prefix="/api/sources", tags=["sources"])


class SourceSummaryOut(BaseModel):
    """Typed summary of an allowlisted official source."""

    id: str
    url: str
    publisher: str
    scheme_name: str | None
    doc_type: str
    fetch_status: str
    last_checked_at: datetime | None
    extracted_claims: list[Any]
    chunk_count: int


class CorpusRefreshOut(BaseModel):
    """Summary returned after refreshing official sources."""

    total_sources: int
    succeeded: int
    failed: int


@router.get("", response_model=list[SourceSummaryOut])
def list_sources(db: Session = Depends(get_db)) -> list[SourceSummaryOut]:  # noqa: B008
    """List allowlisted official sources, syncing registry defaults if empty."""
    rows = list(
        db.scalars(select(SourceRegistry).order_by(SourceRegistry.publisher, SourceRegistry.url))
    )
    if not rows:
        rows = sync_allowlist_registry(db)
        db.commit()

    chunk_counts = dict(
        db.execute(
            select(OfficialCorpusChunk.source_id, func.count(OfficialCorpusChunk.id)).group_by(
                OfficialCorpusChunk.source_id
            )
        ).all()
    )

    return [
        SourceSummaryOut(
            id=row.id,
            url=row.url,
            publisher=row.publisher,
            scheme_name=row.scheme_name,
            doc_type=row.doc_type,
            fetch_status=row.fetch_status,
            last_checked_at=row.last_checked_at,
            extracted_claims=list(row.extracted_claims or []),
            chunk_count=int(chunk_counts.get(row.id, 0)),
        )
        for row in rows
    ]


@router.post("/refresh", response_model=CorpusRefreshOut)
def trigger_corpus_refresh(db: Session = Depends(get_db)) -> CorpusRefreshOut:  # noqa: B008
    """Fetch and re-index all allowlisted official sources."""
    summary = refresh_official_corpus(db)
    return CorpusRefreshOut(
        total_sources=summary.total_sources,
        succeeded=summary.succeeded,
        failed=summary.failed,
    )
