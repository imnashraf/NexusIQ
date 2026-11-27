from __future__ import annotations

import re
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.db.models import SourceRegistry
from app.guardrails.validators import SourceAllowlistValidator
from ingestion.common import (
    detect_plan_type,
    extract_html_text,
    extract_pdf_text,
    extract_regex_claims,
    fetch_allowlisted_url,
    upsert_source_chunks,
)

_HDFC_CLAIM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Expense Ratio",
        re.compile(r"(?i)[^.\n]*(?:expense\s+ratio|TER)[^.\n]*\d+(?:\.\d+)?%[^.\n]*"),
    ),
    (
        "Exit Load",
        re.compile(r"(?i)[^.\n]*exit\s+load[^.\n]*(?:\d+(?:\.\d+)?%|nil|zero)[^.\n]*"),
    ),
    (
        "Minimum Investment",
        re.compile(r"(?i)[^.\n]*minimum\s+(?:SIP|application|investment)[^.\n]*\d+[^.\n]*"),
    ),
    (
        "Benchmark",
        re.compile(r"(?i)[^.\n]*benchmark[^.\n]*NIFTY[^.\n]*"),
    ),
)


def extract_hdfc_scheme_claims(text: str) -> list[str]:
    """Extract factual scheme claims (TER, exit load, min SIP, benchmark) from HDFC docs."""
    return extract_regex_claims(text, _HDFC_CLAIM_PATTERNS)


def ingest_hdfc_source(
    session: Session,
    entry: dict[str, Any],
    *,
    client: httpx.Client | None = None,
    allowlist: SourceAllowlistValidator | None = None,
) -> SourceRegistry:
    """Fetch and index an official HDFC Mutual Fund scheme page or statutory PDF."""
    url = str(entry["url"])
    scheme_name = entry.get("scheme_name")
    doc_types = entry.get("doc_types") or ["scheme_page"]
    doc_type = str(doc_types[0])
    validator = allowlist or SourceAllowlistValidator()

    outcome = fetch_allowlisted_url(url, validator, client=client)
    if not outcome.ok:
        return upsert_source_chunks(
            session,
            url=url,
            publisher="AMC",
            scheme_name=scheme_name,
            doc_type=doc_type,
            text=None,
            claims=[],
        )

    is_pdf = "pdf" in outcome.content_type.lower() or outcome.final_url.lower().endswith(".pdf")
    if is_pdf:
        text = extract_pdf_text(outcome.content_bytes)
        if doc_type == "scheme_page":
            doc_type = "sid"
    else:
        text = extract_html_text(outcome.content_bytes.decode("utf-8", errors="replace"))

    claims = extract_hdfc_scheme_claims(text)
    return upsert_source_chunks(
        session,
        url=url,
        publisher="AMC",
        scheme_name=scheme_name,
        doc_type=doc_type,
        text=text,
        claims=claims,
        plan_type=detect_plan_type(text),
    )
