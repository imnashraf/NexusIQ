from __future__ import annotations

import hashlib
import io
import math
import re
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
import truststore
from bs4 import BeautifulSoup
from pypdf import PdfReader
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import OfficialCorpusChunk, SourceRegistry
from app.guardrails.pii import redact_pii
from app.guardrails.validators import SourceAllowlistValidator

EMBEDDING_DIMS = 1536


@dataclass(frozen=True, slots=True)
class FetchOutcome:
    """Result of fetching an allowlisted official URL."""

    ok: bool
    final_url: str
    content_bytes: bytes = b""
    content_type: str = ""
    error: str = ""


def sha256_bytes(data: bytes) -> str:
    """Return hex SHA-256 digest for raw bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    """Return hex SHA-256 digest for UTF-8 text."""
    return sha256_bytes(text.encode("utf-8"))


def deterministic_embedding(text: str, dims: int = EMBEDDING_DIMS) -> list[float]:
    """Generate a normalized deterministic embedding vector for offline/hybrid indexing."""
    vec = [0.0] * dims
    tokens = re.findall(r"[a-z0-9]{2,}", text.lower())
    if not tokens:
        return vec
    for token in tokens:
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "big") % dims
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[bucket] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [v / norm for v in vec]
    return vec


def extract_html_text(raw_html: str) -> str:
    """Extract clean readable text from HTML, stripping nav/script/style boilerplate."""
    soup = BeautifulSoup(raw_html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    lines = [line.strip() for line in soup.get_text(separator="\n").splitlines()]
    non_empty = [line for line in lines if line]
    return "\n".join(non_empty)


def extract_pdf_text(pdf_bytes: bytes) -> str:
    """Extract text across all pages of a statutory PDF (SID/KIM/Factsheet/Circular)."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages: list[str] = []
    for page in reader.pages:
        extracted = page.extract_text() or ""
        cleaned = "\n".join(ln.strip() for ln in extracted.splitlines() if ln.strip())
        if cleaned:
            pages.append(cleaned)
    return "\n\n".join(pages)


def chunk_text(text: str, *, max_chars: int = 900, overlap: int = 120) -> list[str]:
    """Split normalized text into overlapping chunks suitable for hybrid RAG retrieval."""
    normalized = re.sub(r"\s+", " ", text).strip()
    if not normalized:
        return []
    if len(normalized) <= max_chars:
        return [normalized]

    chunks: list[str] = []
    start = 0
    step = max(1, max_chars - overlap)
    while start < len(normalized):
        end = min(len(normalized), start + max_chars)
        chunk = normalized[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(normalized):
            break
        start += step
    return chunks


def detect_plan_type(text: str) -> str:
    """Tag chunk/claim plan type to prevent Direct vs Regular confusion (ING-02)."""
    lowered = text.lower()
    has_direct = "direct plan" in lowered or "direct growth" in lowered
    has_regular = "regular plan" in lowered or "regular growth" in lowered
    if has_direct and not has_regular:
        return "Direct"
    if has_regular and not has_direct:
        return "Regular"
    if has_direct and has_regular:
        return "Direct+Regular"
    return "General"


def create_official_http_client(timeout_seconds: float = 20.0) -> httpx.Client:
    """Create an httpx.Client configured with OS truststore TLS and NexusIQ User-Agent."""
    ssl_ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    return httpx.Client(
        timeout=timeout_seconds,
        follow_redirects=True,
        verify=ssl_ctx,
        headers={"User-Agent": "Mozilla/5.0 (NexusIQ-Verifier/1.0)"},
    )


def fetch_allowlisted_url(
    url: str,
    allowlist: SourceAllowlistValidator,
    client: httpx.Client | None = None,
    *,
    timeout_seconds: float = 20.0,
) -> FetchOutcome:
    """Fetch an official URL and reject any redirect landing outside the allowlist (ING-01)."""
    if not allowlist.is_allowed_domain(url):
        return FetchOutcome(ok=False, final_url=url, error=f"Domain not allowlisted: {url}")

    owns_client = client is None
    active_client = client or create_official_http_client(timeout_seconds=timeout_seconds)
    try:
        response = active_client.get(url)
        final_url = str(response.url)
        redirect_check = allowlist.validate_redirect_chain(final_url)
        if not redirect_check.is_valid:
            return FetchOutcome(
                ok=False,
                final_url=final_url,
                error="; ".join(redirect_check.errors),
            )
        if response.status_code >= 400:
            return FetchOutcome(
                ok=False,
                final_url=final_url,
                error=f"HTTP {response.status_code}",
            )
        if not response.content or not response.content.strip():
            return FetchOutcome(
                ok=False,
                final_url=final_url,
                error="Empty response body",
            )
        return FetchOutcome(
            ok=True,
            final_url=final_url,
            content_bytes=response.content,
            content_type=response.headers.get("content-type", ""),
        )
    except httpx.HTTPError as exc:
        return FetchOutcome(ok=False, final_url=url, error=str(exc))
    finally:
        if owns_client:
            active_client.close()


def extract_regex_claims(text: str, patterns: tuple[tuple[str, re.Pattern[str]], ...]) -> list[str]:
    """Extract concise, deduplicated factual sentences/snippets matching statutory patterns."""
    claims: list[str] = []
    seen: set[str] = set()
    for label, pattern in patterns:
        for match in pattern.finditer(text):
            snippet = re.sub(r"\s+", " ", match.group(0)).strip()
            formatted = f"{label}: {snippet}"
            if formatted not in seen:
                seen.add(formatted)
                claims.append(formatted)
            if len(claims) >= 12:
                return claims
    return claims


def upsert_source_chunks(
    session: Session,
    *,
    url: str,
    publisher: str,
    scheme_name: str | None,
    doc_type: str,
    text: str | None,
    claims: list[str],
    plan_type: str | None = None,
    embed_fn: Callable[[str], list[float]] = deterministic_embedding,
) -> SourceRegistry:
    """Upsert official source metadata and corpus chunks without wiping valid data on failure."""
    now = datetime.now(UTC)
    source = session.scalar(select(SourceRegistry).where(SourceRegistry.url == url))
    if source is None:
        source = SourceRegistry(
            url=url,
            publisher=publisher,
            scheme_name=scheme_name,
            doc_type=doc_type,
            fetch_status="pending",
            extracted_claims=[],
        )
        session.add(source)
        session.flush()

    cleaned_text = redact_pii(text or "").strip()
    if not cleaned_text:
        # ING-03: Preserve previously valid chunks & last_checked_at when refresh fails.
        source.fetch_status = "refresh_failed"
        session.flush()
        return source

    new_hash = sha256_text(cleaned_text)
    source.publisher = publisher
    source.scheme_name = scheme_name
    source.doc_type = doc_type
    source.last_checked_at = now
    source.fetch_status = "ok"
    source.extracted_claims = [redact_pii(c) for c in claims]

    existing_chunks = session.scalar(
        select(OfficialCorpusChunk.id).where(OfficialCorpusChunk.source_id == source.id).limit(1)
    )
    if source.content_hash == new_hash and existing_chunks is not None:
        session.flush()
        return source

    source.content_hash = new_hash
    session.execute(delete(OfficialCorpusChunk).where(OfficialCorpusChunk.source_id == source.id))

    resolved_plan = plan_type or detect_plan_type(cleaned_text)
    for chunk in chunk_text(cleaned_text):
        session.add(
            OfficialCorpusChunk(
                source_id=source.id,
                url=url,
                scheme_name=scheme_name,
                plan_type=resolved_plan,
                doc_type=doc_type,
                chunk_text=chunk,
                embedding=embed_fn(chunk),
                last_checked_at=now,
                content_hash=new_hash,
            )
        )
    session.flush()
    return source
