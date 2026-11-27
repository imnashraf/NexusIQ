from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.db.models import SourceRegistry
from app.guardrails.validators import SourceAllowlistValidator
from ingestion.common import (
    detect_plan_type,
    extract_html_text,
    extract_pdf_text,
    fetch_allowlisted_url,
    upsert_source_chunks,
)


@dataclass(frozen=True, slots=True)
class AmfiNavRecord:
    """Parsed row from official AMFI NAVAll.txt feed."""

    scheme_code: str
    isin_growth: str
    isin_reinvestment: str
    scheme_name: str
    nav: str
    nav_date: str
    plan_type: str


def parse_amfi_nav_text(
    raw_text: str,
    *,
    scheme_keywords: tuple[str, ...] = ("hdfc",),
) -> list[AmfiNavRecord]:
    """Parse AMFI semicolon-delimited NAVAll.txt feed into structured scheme records."""
    records: list[AmfiNavRecord] = []
    lowered_keywords = tuple(k.lower() for k in scheme_keywords)

    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or ";" not in line:
            continue
        parts = [part.strip() for part in line.split(";")]
        if len(parts) < 6 or not parts[0].isdigit():
            continue

        scheme_name = parts[3]
        if lowered_keywords and not any(kw in scheme_name.lower() for kw in lowered_keywords):
            continue

        records.append(
            AmfiNavRecord(
                scheme_code=parts[0],
                isin_growth=parts[1],
                isin_reinvestment=parts[2],
                scheme_name=scheme_name,
                nav=parts[4],
                nav_date=parts[5],
                plan_type=detect_plan_type(scheme_name),
            )
        )
    return records


def ingest_amfi_or_sebi_source(
    session: Session,
    entry: dict[str, Any],
    *,
    publisher: str,
    client: httpx.Client | None = None,
    allowlist: SourceAllowlistValidator | None = None,
) -> SourceRegistry:
    """Fetch and index AMFI NAV feeds/portals or SEBI mutual fund regulatory pages."""
    url = str(entry["url"])
    doc_type = str((entry.get("doc_types") or ["portal"])[0])
    validator = allowlist or SourceAllowlistValidator()

    outcome = fetch_allowlisted_url(url, validator, client=client)
    if not outcome.ok:
        return upsert_source_chunks(
            session,
            url=url,
            publisher=publisher,
            scheme_name=None,
            doc_type=doc_type,
            text=None,
            claims=[],
        )

    if doc_type == "nav_feed" or url.endswith("NAVAll.txt"):
        raw_feed = outcome.content_bytes.decode("utf-8", errors="replace")
        records = parse_amfi_nav_text(raw_feed)
        lines = [
            f"AMFI Code {r.scheme_code} | {r.scheme_name} ({r.plan_type}) | "
            f"NAV: Rs. {r.nav} as of {r.nav_date}"
            for r in records
        ]
        text = "\n".join(lines)
        claims = lines[:10]
        return upsert_source_chunks(
            session,
            url=url,
            publisher=publisher,
            scheme_name=None,
            doc_type=doc_type,
            text=text,
            claims=claims,
            plan_type="Direct+Regular",
        )

    is_pdf = "pdf" in outcome.content_type.lower() or outcome.final_url.lower().endswith(".pdf")
    if is_pdf:
        text = extract_pdf_text(outcome.content_bytes)
    else:
        text = extract_html_text(outcome.content_bytes.decode("utf-8", errors="replace"))

    sentences = [s.strip() for s in text.splitlines() if len(s.strip()) > 30][:8]
    return upsert_source_chunks(
        session,
        url=url,
        publisher=publisher,
        scheme_name=None,
        doc_type=doc_type,
        text=text,
        claims=sentences,
    )
