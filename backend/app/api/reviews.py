from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import PlayStoreReview
from app.db.session import get_db
from ingestion.playstore_ingestor import ingest_review_records, ingest_reviews_csv

router = APIRouter(prefix="/api/reviews", tags=["reviews"])


class ReviewItemIn(BaseModel):
    """Single Play Store review item (reviewer identity ignored/dropped)."""

    content: str
    score: int = Field(default=3, ge=1, le=5)
    thumbsUpCount: int = Field(default=0, ge=0)
    reviewCreatedVersion: str | None = None
    at: str | None = None


class ReviewBatchIn(BaseModel):
    """JSON batch payload for review ingestion."""

    batch_id: str | None = None
    reviews: list[ReviewItemIn]


class ReviewIngestOut(BaseModel):
    """Ingestion summary metrics."""

    batch_id: str
    ingested_count: int
    pii_redacted_count: int
    duplicates_skipped: int


class PlayStoreReviewOut(BaseModel):
    """Sanitized Play Store review record."""

    id: str
    content_redacted: str
    rating: int
    review_date: datetime
    app_version: str | None
    thumbs_up_count: int
    batch_id: str


@router.post("/ingest", response_model=ReviewIngestOut)
def ingest_reviews_json(
    payload: ReviewBatchIn,
    db: Session = Depends(get_db),  # noqa: B008
) -> ReviewIngestOut:
    """Ingest a JSON batch of Play Store reviews with PII scrubbing and spam deduplication."""
    records: list[dict[str, Any]] = [item.model_dump() for item in payload.reviews]
    summary = ingest_review_records(db, records, batch_id=payload.batch_id)
    return ReviewIngestOut(
        batch_id=summary.batch_id,
        ingested_count=summary.ingested_count,
        pii_redacted_count=summary.pii_redacted_count,
        duplicates_skipped=summary.duplicates_skipped,
    )


@router.post("/ingest-csv", response_model=ReviewIngestOut)
async def ingest_reviews_csv_upload(
    file: UploadFile = File(...),  # noqa: B008
    batch_id: str | None = Form(default=None),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ReviewIngestOut:
    """Upload a Groww Play Store CSV file, drop userName, scrub PII, and store clean reviews."""
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded CSV file is empty.")
    text = raw_bytes.decode("utf-8", errors="replace")
    summary = ingest_reviews_csv(db, text, batch_id=batch_id)
    return ReviewIngestOut(
        batch_id=summary.batch_id,
        ingested_count=summary.ingested_count,
        pii_redacted_count=summary.pii_redacted_count,
        duplicates_skipped=summary.duplicates_skipped,
    )


@router.get("", response_model=list[PlayStoreReviewOut])
def list_reviews(
    batch_id: str | None = Query(default=None),  # noqa: B008
    limit: int = Query(default=50, ge=1, le=500),  # noqa: B008
    offset: int = Query(default=0, ge=0),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> list[PlayStoreReviewOut]:
    """List ingested PII-scrubbed Play Store reviews."""
    stmt = select(PlayStoreReview).order_by(PlayStoreReview.review_date.desc())
    if batch_id:
        stmt = stmt.where(PlayStoreReview.batch_id == batch_id)
    rows = db.scalars(stmt.offset(offset).limit(limit)).all()
    return [
        PlayStoreReviewOut(
            id=row.id,
            content_redacted=row.content_redacted,
            rating=row.rating,
            review_date=row.review_date,
            app_version=row.app_version,
            thumbs_up_count=row.thumbs_up_count,
            batch_id=row.batch_id,
        )
        for row in rows
    ]


@router.get("/{review_id}", response_model=PlayStoreReviewOut)
def get_review_by_id(
    review_id: str,
    db: Session = Depends(get_db),  # noqa: B008
) -> PlayStoreReviewOut:
    """Fetch one PII-scrubbed Play Store review by ID for Pulse quote traceability."""
    row = db.get(PlayStoreReview, review_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    return PlayStoreReviewOut(
        id=row.id,
        content_redacted=row.content_redacted,
        rating=row.rating,
        review_date=row.review_date,
        app_version=row.app_version,
        thumbs_up_count=row.thumbs_up_count,
        batch_id=row.batch_id,
    )
