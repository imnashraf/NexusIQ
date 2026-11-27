from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from app.config import Settings, get_settings, load_allowlist_config
from app.guardrails.pii import scan_and_redact_pii

_URL_RE = re.compile(r"https?://[^\s<>)\"'\]】}]+")
_BULLET_LINE_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\S+")
_HTML_LIST_ITEM_RE = re.compile(r"<li\b[^>]*>", re.IGNORECASE)

_ABBREVIATIONS = (
    "Rs.",
    "No.",
    "w.e.f.",
    "i.e.",
    "e.g.",
    "Dr.",
    "Mr.",
    "Mrs.",
    "Ms.",
    "Ltd.",
    "Pvt.",
    "Inc.",
    "vs.",
    "approx.",
    "etc.",
)

_ADVICE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?i)\b(?:you\s+should|we\s+recommend|i\s+recommend)\s+(?:invest|buy|sell|redeem|switch)\b"
    ),
    re.compile(r"(?i)\b(?:buy\s+now|sell\s+now|best\s+fund|better\s+fund\s+to\s+invest)\b"),
    re.compile(r"(?i)\b(?:guaranteed\s+returns?|assured\s+returns?|will\s+give\s+\d+%)\b"),
    re.compile(r"(?i)\bexpected\s+to\s+(?:outperform|double|beat\s+the\s+market)\b"),
)


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """Structured result emitted by deterministic guardrail validators."""

    is_valid: bool
    errors: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


def extract_urls(text: str) -> list[str]:
    """Extract HTTP(S) URLs while stripping trailing punctuation or enclosing brackets."""
    return [match.group(0).rstrip(".,;:!?】])}'\"") for match in _URL_RE.finditer(text)]


def count_sentences(text: str) -> int:
    """Split text into sentences while protecting URLs, decimals, and abbreviations."""
    cleaned = text.strip()
    if not cleaned:
        return 0

    protected = _URL_RE.sub(" __URL__ ", cleaned)
    protected = re.sub(r"(?<=\d)\.(?=\d)", "__DOT__", protected)
    for idx, abbr in enumerate(_ABBREVIATIONS):
        protected = re.sub(
            re.escape(abbr),
            f"__ABBR_{idx}__",
            protected,
            flags=re.IGNORECASE,
        )

    parts = [
        segment.strip() for segment in re.split(r"[.!?]+(?:\s+|$)", protected) if segment.strip()
    ]
    return len(parts)


def count_bullets(text: str) -> int:
    """Count all Markdown (top-level + nested) and HTML list items."""
    md_count = sum(1 for line in text.splitlines() if _BULLET_LINE_RE.match(line))
    html_count = len(_HTML_LIST_ITEM_RE.findall(text))
    return md_count + html_count


def _normalize_url(url: str) -> str:
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/") or "/"
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{scheme}://{netloc}{path}{query}"


class SourceAllowlistValidator:
    """Validates URLs strictly against official AMC, AMFI, SEBI, and Groww allowlists."""

    def __init__(
        self,
        allowed_domains: set[str] | None = None,
        registered_urls: set[str] | None = None,
        settings: Settings | None = None,
    ) -> None:
        if allowed_domains is None:
            config = load_allowlist_config(settings or get_settings())
            allowed_domains = {str(d).lower().strip() for d in config.get("allowed_domains", [])}
        self.allowed_domains = allowed_domains
        self.registered_urls = (
            {_normalize_url(u) for u in registered_urls} if registered_urls is not None else None
        )

    def is_allowed_domain(self, url: str) -> bool:
        """Verify exact host or proper subdomain membership (blocks suffix spoofing)."""
        parsed = urlparse(url.strip())
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            return False
        host = parsed.hostname.lower()
        return any(host == domain or host.endswith(f".{domain}") for domain in self.allowed_domains)

    def is_allowed_url(self, url: str) -> bool:
        """Verify domain allowlist and optional exact registered URL membership."""
        if not self.is_allowed_domain(url):
            return False
        if self.registered_urls is not None:
            return _normalize_url(url) in self.registered_urls
        return True

    def validate_redirect_chain(self, final_url: str) -> ValidationResult:
        """Ensure final resolved URL after HTTP redirects remains allowlisted."""
        if not self.is_allowed_domain(final_url):
            return ValidationResult(
                is_valid=False,
                errors=(f"Redirected URL falls outside official allowlist: {final_url}",),
            )
        return ValidationResult(is_valid=True, metadata={"final_url": _normalize_url(final_url)})


class DraftValidator:
    """Enforces <=3 sentences, 1 allowlisted citation, footer, and routing note."""

    def __init__(
        self,
        allowlist: SourceAllowlistValidator | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.allowlist = allowlist or SourceAllowlistValidator(settings=self.settings)

    def validate(
        self,
        draft_text: str,
        citation_url: str | None,
        last_updated: str,
        routing_note: str,
        *,
        require_citation: bool = True,
    ) -> ValidationResult:
        errors: list[str] = []

        if scan_and_redact_pii(draft_text).has_pii:
            errors.append("Draft text contains unredacted PII.")

        sentence_count = count_sentences(draft_text)
        if sentence_count == 0:
            errors.append("Draft text cannot be empty.")
        elif sentence_count > self.settings.MAX_DRAFT_SENTENCES:
            errors.append(
                f"Draft exceeds {self.settings.MAX_DRAFT_SENTENCES} sentences "
                f"(got {sentence_count})."
            )

        inline_urls = extract_urls(draft_text)
        all_citations = [u for u in ([citation_url] if citation_url else inline_urls) if u]
        if require_citation:
            if len(all_citations) != self.settings.DRAFT_CITATION_COUNT:
                errors.append(
                    f"Draft must have exactly {self.settings.DRAFT_CITATION_COUNT} citation link "
                    f"(got {len(all_citations)})."
                )
            elif not self.allowlist.is_allowed_url(all_citations[0]):
                errors.append(f"Citation URL is not allowlisted: {all_citations[0]}")
            if (
                citation_url
                and inline_urls
                and any(not self.allowlist.is_allowed_url(u) for u in inline_urls)
            ):
                errors.append("Draft contains an unallowlisted inline URL.")
        elif citation_url and not self.allowlist.is_allowed_url(citation_url):
            errors.append(f"Optional educational URL is not allowlisted: {citation_url}")

        if not last_updated.strip():
            errors.append("Draft must include a non-empty last_updated footer.")
        if not routing_note.strip():
            errors.append("Draft must include a non-empty internal routing_note.")

        return ValidationResult(
            is_valid=not errors,
            errors=tuple(errors),
            metadata={"sentence_count": sentence_count, "citations": all_citations},
        )


class PulseValidator:
    """Enforces <=250 words, top 3 themes, 3 exact-substring PII-free quotes, and 3 action ideas."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def validate(
        self,
        pulse_markdown: str,
        top_themes: list[str],
        verbatim_quotes: list[dict[str, str]],
        action_ideas: list[str],
        review_texts_by_id: dict[str, str],
        *,
        allow_sparse: bool = False,
    ) -> ValidationResult:
        errors: list[str] = []

        if scan_and_redact_pii(pulse_markdown).has_pii:
            errors.append("Weekly pulse markdown contains unredacted PII.")

        word_count = len(pulse_markdown.split())
        if word_count == 0:
            errors.append("Weekly pulse cannot be empty.")
        elif word_count > self.settings.MAX_PULSE_WORDS:
            errors.append(
                f"Weekly pulse exceeds {self.settings.MAX_PULSE_WORDS} words (got {word_count})."
            )

        if not allow_sparse:
            if len(top_themes) != 3:
                errors.append(
                    f"Weekly pulse must identify exactly 3 top themes (got {len(top_themes)})."
                )
            if len(verbatim_quotes) != 3:
                errors.append(
                    "Weekly pulse must include exactly 3 verbatim quotes "
                    f"(got {len(verbatim_quotes)})."
                )
            if len(action_ideas) != 3:
                errors.append(
                    f"Weekly pulse must recommend exactly 3 action ideas (got {len(action_ideas)})."
                )
        elif len(top_themes) > 3 or len(verbatim_quotes) > 3 or len(action_ideas) > 3:
            errors.append("Sparse weekly pulse cannot exceed 3 themes, quotes, or action ideas.")

        for idx, item in enumerate(verbatim_quotes):
            review_id = str(item.get("review_id", "")).strip()
            quote = str(item.get("quote", "")).strip()
            if not review_id or review_id not in review_texts_by_id:
                errors.append(f"Quote {idx + 1} references unknown review_id '{review_id}'.")
                continue
            if not quote or quote not in review_texts_by_id[review_id]:
                errors.append(
                    f"Quote {idx + 1} is not an exact verbatim substring of review '{review_id}'."
                )
            if scan_and_redact_pii(quote).has_pii:
                errors.append(f"Quote {idx + 1} contains unredacted PII.")

        return ValidationResult(
            is_valid=not errors,
            errors=tuple(errors),
            metadata={"word_count": word_count},
        )


class ExplainerValidator:
    """Enforces <=6 bullets, 2 allowlisted official links, and strict facts-only content."""

    def __init__(
        self,
        allowlist: SourceAllowlistValidator | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.allowlist = allowlist or SourceAllowlistValidator(settings=self.settings)

    def validate(self, bullets: list[str], official_links: list[str]) -> ValidationResult:
        errors: list[str] = []
        combined_text = "\n".join(bullets)

        if scan_and_redact_pii(combined_text).has_pii:
            errors.append("Canonical explainer contains unredacted PII.")

        # Count each list element plus any nested sub-bullets inside an element.
        effective_bullets = 0
        for item in bullets:
            nested = count_bullets(item)
            starts_with_bullet = bool(_BULLET_LINE_RE.match(item.lstrip()))
            effective_bullets += max(1, nested) if starts_with_bullet else (1 + nested)
        if not bullets:
            errors.append("Canonical explainer must include at least 1 bullet.")
        elif effective_bullets > self.settings.MAX_EXPLAINER_BULLETS:
            errors.append(
                f"Canonical explainer exceeds {self.settings.MAX_EXPLAINER_BULLETS} bullets "
                f"(got {effective_bullets})."
            )

        if len(official_links) != self.settings.EXPLAINER_LINK_COUNT:
            errors.append(
                f"Canonical explainer must include exactly {self.settings.EXPLAINER_LINK_COUNT} "
                f"official links (got {len(official_links)})."
            )
        else:
            for link in official_links:
                if not self.allowlist.is_allowed_url(link):
                    errors.append(f"Explainer official link is not allowlisted: {link}")

        for pattern in _ADVICE_PATTERNS:
            if pattern.search(combined_text):
                errors.append(
                    "Canonical explainer contains prohibited investment advice or predictions."
                )
                break

        return ValidationResult(
            is_valid=not errors,
            errors=tuple(errors),
            metadata={"bullet_count": effective_bullets},
        )
