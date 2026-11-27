from __future__ import annotations

import re
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.db.models import SourceRegistry
from app.guardrails.validators import SourceAllowlistValidator
from ingestion.common import (
    extract_html_text,
    extract_regex_claims,
    fetch_allowlisted_url,
    upsert_source_chunks,
)

_GROWW_CLAIM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "KYC Fee",
        re.compile(r"(?i)[^.\n]*KYC[^.\n]*(?:₹\s*0|Rs\.?\s*0|zero\s+fee|no\s+fee|free)[^.\n]*"),
    ),
    (
        "Direct Plan",
        re.compile(r"(?i)[^.\n]*direct\s+(?:mutual\s+fund|plan)[^.\n]*(?:commission|expense)[^.\n]*"),
    ),
    (
        "SIP Exit Load",
        re.compile(r"(?i)[^.\n]*(?:SIP|installment)[^.\n]*exit\s+load[^.\n]*"),
    ),
    (
        "Redemption Charge",
        re.compile(r"(?i)[^.\n]*(?:redeem|redemption)[^.\n]*(?:charge|fee|exit\s+load)[^.\n]*"),
    ),
)


def extract_groww_claims(text: str) -> list[str]:
    """Extract factual platform/process claims from allowlisted Groww help pages."""
    return extract_regex_claims(text, _GROWW_CLAIM_PATTERNS)


def ingest_groww_source(
    session: Session,
    entry: dict[str, Any],
    *,
    client: httpx.Client | None = None,
    allowlist: SourceAllowlistValidator | None = None,
) -> SourceRegistry:
    """Fetch and index an allowlisted Groww Help or Mutual Fund page."""
    url = str(entry["url"])
    doc_type = str((entry.get("doc_types") or ["help_docs"])[0])
    validator = allowlist or SourceAllowlistValidator()

    outcome = fetch_allowlisted_url(url, validator, client=client)
    if not outcome.ok:
        return upsert_source_chunks(
            session,
            url=url,
            publisher="Groww",
            scheme_name=entry.get("scheme_name"),
            doc_type=doc_type,
            text=None,
            claims=[],
        )

    text = extract_html_text(outcome.content_bytes.decode("utf-8", errors="replace"))
    claims = extract_groww_claims(text)
    return upsert_source_chunks(
        session,
        url=url,
        publisher="Groww",
        scheme_name=entry.get("scheme_name"),
        doc_type=doc_type,
        text=text,
        claims=claims,
    )
