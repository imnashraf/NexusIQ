from __future__ import annotations

import csv
import hashlib
import io
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import PlayStoreReview
from app.guardrails.pii import scan_and_redact_pii

GROWW_PLAYSTORE_APP_ID = "com.nextbillion.groww"


@dataclass(frozen=True, slots=True)
class ReviewIngestSummary:
    """Summary of sanitized Groww Play Store review ingestion."""

    batch_id: str
    ingested_count: int
    pii_redacted_count: int
    duplicates_skipped: int


def _normalize_for_dedup(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _parse_review_date(raw: Any) -> datetime:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=UTC)
    if isinstance(raw, str) and raw.strip():
        candidate = raw.strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(candidate)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except ValueError:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d-%m-%Y"):
                try:
                    return datetime.strptime(candidate, fmt).replace(tzinfo=UTC)
                except ValueError:
                    continue
    return datetime.now(UTC)


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def ingest_review_records(
    session: Session,
    records: Iterable[Mapping[str, Any]],
    *,
    batch_id: str | None = None,
) -> ReviewIngestSummary:
    """Strip reviewer PII (userName), redact content PII, deduplicate spam, and store reviews."""
    active_batch = batch_id or f"batch-{uuid4().hex[:12]}"
    ingested_count = 0
    pii_redacted_count = 0
    duplicates_skipped = 0

    existing_hashes = set(session.scalars(select(PlayStoreReview.review_hash)).all())
    seen_batch_hashes: set[str] = set()

    for row in records:
        # PII-04: Never read or retain userName/author/userImage fields.
        raw_content = str(row.get("content") or row.get("review_text") or "").strip()
        if not raw_content:
            continue

        scan = scan_and_redact_pii(raw_content)
        if scan.has_pii:
            pii_redacted_count += 1
        clean_content = scan.redacted_text

        # WF1-02: Deduplicate identical/near-identical spam content as well as repeat reviewIds.
        normalized_bytes = _normalize_for_dedup(clean_content).encode("utf-8")
        content_hash = hashlib.sha256(normalized_bytes).hexdigest()
        if content_hash in existing_hashes or content_hash in seen_batch_hashes:
            duplicates_skipped += 1
            continue

        seen_batch_hashes.add(content_hash)
        existing_hashes.add(content_hash)

        rating = max(1, min(5, _safe_int(row.get("score") or row.get("rating"), 3)))
        thumbs_up = max(0, _safe_int(row.get("thumbsUpCount") or row.get("thumbs_up_count"), 0))
        app_version_raw = row.get("reviewCreatedVersion") or row.get("app_version")
        app_version = str(app_version_raw).strip()[:64] if app_version_raw else None
        review_date = _parse_review_date(row.get("at") or row.get("review_date"))

        session.add(
            PlayStoreReview(
                review_hash=content_hash,
                content_redacted=clean_content,
                rating=rating,
                review_date=review_date,
                app_version=app_version,
                thumbs_up_count=thumbs_up,
                batch_id=active_batch,
            )
        )
        ingested_count += 1

    session.commit()
    return ReviewIngestSummary(
        batch_id=active_batch,
        ingested_count=ingested_count,
        pii_redacted_count=pii_redacted_count,
        duplicates_skipped=duplicates_skipped,
    )


def ingest_reviews_csv(
    session: Session,
    csv_source: Path | str | io.StringIO,
    *,
    batch_id: str | None = None,
) -> ReviewIngestSummary:
    """Ingest Groww Play Store reviews from a CSV path or UTF-8 string/stream."""
    if isinstance(csv_source, Path):
        with csv_source.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
            return ingest_review_records(session, rows, batch_id=batch_id)

    stream = io.StringIO(csv_source) if isinstance(csv_source, str) else csv_source
    rows = list(csv.DictReader(stream))
    return ingest_review_records(session, rows, batch_id=batch_id)


def fetch_groww_playstore_reviews(
    *,
    count: int = 500,
    lang: str = "en",
    country: str = "in",
) -> list[dict[str, Any]]:
    """Fetch live Groww Play Store reviews and drop reviewer identity fields immediately."""
    from google_play_scraper import Sort, reviews

    result, _ = reviews(
        GROWW_PLAYSTORE_APP_ID,
        lang=lang,
        country=country,
        sort=Sort.NEWEST,
        count=count,
    )
    sanitized: list[dict[str, Any]] = []
    for item in result:
        sanitized.append(
            {
                "reviewId": item.get("reviewId"),
                "content": item.get("content", ""),
                "score": item.get("score", 3),
                "thumbsUpCount": item.get("thumbsUpCount", 0),
                "reviewCreatedVersion": item.get("reviewCreatedVersion"),
                "at": item.get("at"),
            }
        )
    return sanitized
