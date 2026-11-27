from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict, cast

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.llm_client import (
    call_chat_completion,
    has_llm_credentials,
    parse_llm_json_object,
)
from app.config import Settings, get_settings
from app.db.audit import record_audit_log
from app.db.models import (
    CanonicalExplainer,
    OfficialCorpusChunk,
    PlayStoreReview,
    RecurringQuerySignal,
    ReviewTheme,
    SourceRegistry,
    WeeklyPulse,
)
from app.guardrails.pii import scan_and_redact_pii
from app.guardrails.validators import (
    ExplainerValidator,
    PulseValidator,
    SourceAllowlistValidator,
)
from app.mcp_gateway.gate import stage_pulse_approval_actions
from ingestion.common import deterministic_embedding
from ingestion.corpus_runner import sync_allowlist_registry

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _ThemeBucketSpec:
    name: str
    keywords: tuple[str, ...]
    prototype: str
    groundable: bool
    action_idea: str
    default_confusion: str


_THEME_SPECS: tuple[_ThemeBucketSpec, ...] = (
    _ThemeBucketSpec(
        name="KYC & Verification",
        keywords=(
            "kyc",
            "ckyc",
            "ekyc",
            "vkyc",
            "video kyc",
            "aadhaar",
            "pan",
            "verify",
            "verification",
            "rekyc",
            "kra",
            "selfie",
            "document",
            "atak",
            "stuck",
        ),
        prototype="mutual fund kyc verification status aadhaar pan kra pending rejected",
        groundable=True,
        action_idea=(
            "Add real-time KRA/CKYC step tracker and clear zero-fee KYC checklist in onboarding."
        ),
        default_confusion="Users face unclear KYC verification stages, KRA status, and fees.",
    ),
    _ThemeBucketSpec(
        name="Fees & Pricing Confusion",
        keywords=(
            "fee",
            "fees",
            "charge",
            "charges",
            "expense",
            "ratio",
            "ter",
            "exit load",
            "commission",
            "hidden",
            "dp charge",
            "amc",
            "brokerage",
            "gst",
            "stamp duty",
            "direct",
            "regular",
            "pricing",
            "cut",
        ),
        prototype="expense ratio exit load direct plan zero commission fees charges pricing",
        groundable=True,
        action_idea=(
            "Show pre-redemption exit load slab and Direct Plan TER breakdown before order confirm."
        ),
        default_confusion=(
            "Investors are confused by Direct Plan expense ratios, exit loads, and charges."
        ),
    ),
    _ThemeBucketSpec(
        name="Payments & SIP",
        keywords=(
            "payment",
            "upi",
            "autopay",
            "mandate",
            "nach",
            "sip",
            "deduct",
            "deducted",
            "debited",
            "paisa",
            "paise",
            "transaction",
            "bank",
            "netbanking",
            "installment",
            "order",
        ),
        prototype="sip autopay mandate upi payment deducted money debited bank settlement",
        groundable=True,
        action_idea=(
            "Display live UPI/mandate allotment timeline (T+1/T+2) when SIP payment is debited."
        ),
        default_confusion=(
            "Confusion around SIP debit timing versus mutual fund unit allotment lag."
        ),
    ),
    _ThemeBucketSpec(
        name="Withdrawals & Redemption",
        keywords=(
            "withdraw",
            "withdrawal",
            "redeem",
            "redemption",
            "payout",
            "settlement",
            "credit",
            "credited",
            "unsettled",
            "sell",
            "money not received",
            "bank credit",
        ),
        prototype="mutual fund redemption withdrawal payout bank credit timeline settlement",
        groundable=True,
        action_idea=(
            "Surface expected redemption payout date and exit load on the withdraw screen."
        ),
        default_confusion=(
            "Users misunderstand redemption settlement days and applicable exit loads."
        ),
    ),
    _ThemeBucketSpec(
        name="Statements & Tax Reports",
        keywords=(
            "statement",
            "soa",
            "cas",
            "capital gain",
            "tax",
            "pnl",
            "report",
            "download",
            "pdf",
            "folio",
            "elss",
            "itr",
            "holdings",
            "nav",
        ),
        prototype="capital gains tax statement cas soa download folio nav elss lock in",
        groundable=True,
        action_idea=(
            "Add one-tap CAS/capital-gains export with NAV cutoff and ELSS lock-in tooltips."
        ),
        default_confusion=(
            "Confusion locating capital gains statements, folio details, and NAV cutoffs."
        ),
    ),
    _ThemeBucketSpec(
        name="Onboarding & App UX",
        keywords=(
            "login",
            "otp",
            "crash",
            "crashes",
            "freeze",
            "freezes",
            "hang",
            "slow",
            "bug",
            "update",
            "android",
            "register",
            "signup",
            "onboard",
            "account opening",
            "glitch",
            "error",
            "ui",
            "screen",
        ),
        prototype="app crash freeze android update login screen slow bug ux",
        groundable=False,
        action_idea=(
            "Prioritize Android startup stability fix and add offline retry for login screens."
        ),
        default_confusion=(
            "App stability, login freezes, and post-update crashes disrupt onboarding."
        ),
    ),
)

_SPEC_BY_NAME: dict[str, _ThemeBucketSpec] = {spec.name: spec for spec in _THEME_SPECS}

_TECH_ONLY_KEYWORDS = {
    "crash",
    "crashes",
    "freeze",
    "freezes",
    "hang",
    "android",
    "update",
    "login",
    "screen",
    "slow",
    "bug",
    "glitch",
    "app",
    "ui",
    "battery",
}

_PRODUCT_DOC_KEYWORDS = {
    "kyc",
    "ekyc",
    "ckyc",
    "fee",
    "fees",
    "charge",
    "charges",
    "expense",
    "ratio",
    "ter",
    "exit",
    "load",
    "sip",
    "mutual",
    "fund",
    "redeem",
    "redemption",
    "withdraw",
    "statement",
    "tax",
    "nav",
    "direct",
    "regular",
    "folio",
    "mandate",
    "elss",
    "amfi",
    "sebi",
    "hdfc",
}


@dataclass(frozen=True, slots=True)
class ThemeClusterResult:
    """Clustered theme summary backed by real PlayStoreReview IDs."""

    theme_name: str
    review_count: int
    negative_count: int
    is_top_3: bool
    groundable: bool
    confusion_summary: str
    supporting_review_ids: tuple[str, ...]
    action_idea: str
    matched_signal_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PulseSynthesisResult:
    """Validated Weekly Product Pulse output (<=250 words, 3 quotes, 3 action ideas)."""

    pulse_markdown: str
    top_themes: tuple[str, ...]
    verbatim_quotes: tuple[dict[str, str], ...]
    action_ideas: tuple[str, ...]
    is_sparse: bool
    validation_flags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ExplainerDraftResult:
    """Validated Canonical Explainer output (<=6 bullets, 2 official links) or N/A."""

    applicable: bool
    title: str
    bullets: tuple[str, ...]
    official_links: tuple[str, ...]
    target_theme: str
    validation_flags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class WeeklyPulseRunResult:
    """Persisted Workflow 1 artifacts staged up to the Human Approval Gate."""

    pulse: WeeklyPulse
    themes: tuple[ReviewTheme, ...]
    explainer: CanonicalExplainer
    approval_actions: tuple[Any, ...]
    raw_review_count: int
    unique_review_count: int
    is_sparse: bool


class PulseGraphState(TypedDict, total=False):
    """PII-free LangGraph state shared across Workflow 1 nodes."""

    week_start: datetime
    week_end: datetime
    batch_id: str | None
    reviews: list[PlayStoreReview]
    review_texts_by_id: dict[str, str]
    raw_review_count: int
    unique_review_count: int
    is_sparse: bool
    recurring_signal_ids: list[str]
    clusters: list[ThemeClusterResult]
    pulse_synthesis: PulseSynthesisResult
    explainer_draft: ExplainerDraftResult


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=False))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _normalize_dedup_key(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _has_product_doc_relevance(text: str) -> bool:
    tokens = set(re.findall(r"[a-z0-9]{2,}", text.lower()))
    return bool(tokens & _PRODUCT_DOC_KEYWORDS)


def _score_bucket(text: str, spec: _ThemeBucketSpec, proto_vec: list[float]) -> float:
    lowered = text.lower()
    kw_hits = sum(1 for kw in spec.keywords if kw in lowered)
    emb_sim = max(0.0, _cosine_similarity(deterministic_embedding(lowered), proto_vec))
    return (kw_hits * 1.25) + (0.6 * emb_sim)


def _map_signal_to_bucket(signal: RecurringQuerySignal) -> str:
    combined = f"{signal.canonical_topic} {signal.intent or ''}".lower()
    if any(k in combined for k in ("kyc", "verify", "aadhaar", "pan")):
        return "KYC & Verification"
    if any(k in combined for k in ("expense", "exit", "fee", "charge", "ter", "direct", "regular")):
        return "Fees & Pricing Confusion"
    if any(k in combined for k in ("sip", "payment", "upi", "mandate")):
        return "Payments & SIP"
    if any(k in combined for k in ("withdraw", "redeem", "redemption", "payout")):
        return "Withdrawals & Redemption"
    if any(k in combined for k in ("statement", "tax", "cas", "nav", "folio")):
        return "Statements & Tax Reports"
    return "Fees & Pricing Confusion"


def _summarize_theme_confusion(
    spec: _ThemeBucketSpec,
    reviews: list[PlayStoreReview],
    matched_signals: list[RecurringQuerySignal],
) -> str:
    negatives = [r for r in reviews if r.rating <= 3]
    sample_pool = negatives if negatives else reviews
    tokens: list[str] = []
    seen_kw: set[str] = set()
    for rev in sample_pool[:25]:
        lowered = rev.content_redacted.lower()
        for kw in spec.keywords:
            if kw in lowered and kw not in seen_kw:
                seen_kw.add(kw)
                tokens.append(kw)
            if len(tokens) >= 4:
                break
        if len(tokens) >= 4:
            break

    signal_note = ""
    if matched_signals:
        topics = ", ".join(s.canonical_topic for s in matched_signals[:2])
        signal_note = f" Support escalation (>=5x/wk): {topics}."

    if tokens:
        kw_str = ", ".join(tokens)
        return f"{spec.default_confusion} Top reported friction: {kw_str}.{signal_note}".strip()
    return f"{spec.default_confusion}{signal_note}".strip()


def load_batch_reviews(
    session: Session,
    *,
    batch_id: str | None = None,
    week_start: datetime | None = None,
    week_end: datetime | None = None,
) -> tuple[list[PlayStoreReview], datetime, datetime]:
    """Load PII-scrubbed Play Store reviews for a batch or weekly window."""
    now = datetime.now(UTC)
    resolved_end = week_end or now
    resolved_start = week_start or (resolved_end - timedelta(days=7))

    stmt = select(PlayStoreReview).order_by(PlayStoreReview.review_date.desc())
    if batch_id:
        stmt = stmt.where(PlayStoreReview.batch_id == batch_id)
        rows = list(session.scalars(stmt.limit(5000)).all())
        if rows:
            dates = [
                r.review_date if r.review_date.tzinfo else r.review_date.replace(tzinfo=UTC)
                for r in rows
            ]
            resolved_start = week_start or min(dates)
            resolved_end = week_end or max(dates)
        return rows, resolved_start, resolved_end

    if week_start is not None or week_end is not None:
        stmt = stmt.where(
            PlayStoreReview.review_date >= resolved_start,
            PlayStoreReview.review_date <= resolved_end,
        )
        return list(session.scalars(stmt.limit(5000)).all()), resolved_start, resolved_end

    window_stmt = stmt.where(
        PlayStoreReview.review_date >= resolved_start,
        PlayStoreReview.review_date <= resolved_end,
    )
    rows = list(session.scalars(window_stmt.limit(5000)).all())
    if not rows:
        rows = list(session.scalars(stmt.limit(2000)).all())
        if rows:
            dates = [
                r.review_date if r.review_date.tzinfo else r.review_date.replace(tzinfo=UTC)
                for r in rows
            ]
            resolved_start = min(dates)
            resolved_end = max(dates)
    return rows, resolved_start, resolved_end


def cluster_reviews(
    session: Session,
    reviews: list[PlayStoreReview],
) -> tuple[list[ThemeClusterResult], list[PlayStoreReview], int, int, list[str]]:
    """Deduplicate spam, cluster into <=5 themes, merge WF3 signals, and select top 3."""
    raw_count = len(reviews)
    deduped: list[PlayStoreReview] = []
    seen_texts: set[str] = set()
    for rev in reviews:
        cleaned = rev.content_redacted.strip()
        if not cleaned or scan_and_redact_pii(cleaned).has_pii:
            continue
        key = _normalize_dedup_key(cleaned)
        if key in seen_texts:
            continue
        seen_texts.add(key)
        deduped.append(rev)

    if not deduped:
        raise ValueError("No clean Play Store reviews available for clustering.")

    proto_vecs = {spec.name: deterministic_embedding(spec.prototype) for spec in _THEME_SPECS}
    grouped: dict[str, list[PlayStoreReview]] = {spec.name: [] for spec in _THEME_SPECS}

    for rev in deduped:
        best_name = _THEME_SPECS[-1].name
        best_score = -1.0
        for spec in _THEME_SPECS:
            score = _score_bucket(rev.content_redacted, spec, proto_vecs[spec.name])
            if score > best_score:
                best_score = score
                best_name = spec.name
        grouped[best_name].append(rev)

    # Enforce hard cap of <= 5 themes (WF1 spec). Reassign smallest 6th bucket if all 6 populated.
    non_empty = [(name, items) for name, items in grouped.items() if items]
    if len(non_empty) > 5:
        non_empty.sort(key=lambda pair: len(pair[1]), reverse=True)
        kept_names = [name for name, _ in non_empty[:5]]
        overflow_name, overflow_items = non_empty[5]
        grouped[overflow_name] = []
        for rev in overflow_items:
            best_kept = max(
                kept_names,
                key=lambda candidate: _score_bucket(
                    rev.content_redacted, _SPEC_BY_NAME[candidate], proto_vecs[candidate]
                ),
            )
            grouped[best_kept].append(rev)

    surfaced_signals = list(
        session.scalars(
            select(RecurringQuerySignal).where(
                RecurringQuerySignal.surfaced_for_pulse.is_(True),
                RecurringQuerySignal.surfaced_in_pulse_id.is_(None),
            )
        ).all()
    )
    signals_by_bucket: dict[str, list[RecurringQuerySignal]] = {}
    for sig in surfaced_signals:
        bucket_name = _map_signal_to_bucket(sig)
        signals_by_bucket.setdefault(bucket_name, []).append(sig)

    scored_clusters: list[tuple[float, ThemeClusterResult]] = []
    for spec in _THEME_SPECS:
        bucket_reviews = grouped[spec.name]
        matched_sigs = signals_by_bucket.get(spec.name, [])
        if not bucket_reviews and not matched_sigs:
            continue
        neg_count = sum(1 for r in bucket_reviews if r.rating <= 3)
        has_product_terms = any(
            _has_product_doc_relevance(r.content_redacted) for r in bucket_reviews
        )
        is_groundable = spec.groundable and (has_product_terms or bool(matched_sigs))
        rank_score = float(len(bucket_reviews)) + (0.5 * neg_count) + (5.0 * len(matched_sigs))
        cluster = ThemeClusterResult(
            theme_name=spec.name,
            review_count=len(bucket_reviews),
            negative_count=neg_count,
            is_top_3=False,
            groundable=is_groundable,
            confusion_summary=_summarize_theme_confusion(spec, bucket_reviews, matched_sigs),
            supporting_review_ids=tuple(r.id for r in bucket_reviews),
            action_idea=spec.action_idea,
            matched_signal_ids=tuple(s.id for s in matched_sigs),
        )
        scored_clusters.append((rank_score, cluster))

    scored_clusters.sort(key=lambda item: item[0], reverse=True)
    top_k = min(3, len(scored_clusters))
    final_clusters: list[ThemeClusterResult] = []
    for idx, (_, cluster) in enumerate(scored_clusters[:5]):
        final_clusters.append(
            ThemeClusterResult(
                theme_name=cluster.theme_name,
                review_count=cluster.review_count,
                negative_count=cluster.negative_count,
                is_top_3=(idx < top_k),
                groundable=cluster.groundable,
                confusion_summary=cluster.confusion_summary,
                supporting_review_ids=cluster.supporting_review_ids,
                action_idea=cluster.action_idea,
                matched_signal_ids=cluster.matched_signal_ids,
            )
        )

    recurring_ids = [s.id for s in surfaced_signals]
    return final_clusters, deduped, raw_count, len(deduped), recurring_ids


def _exact_verbatim_slice(content_redacted: str, max_len: int = 120) -> str:
    """Return a clean, exact substring of content_redacted (WF1-03, WF1-06)."""
    stripped = content_redacted.strip()
    if len(stripped) <= max_len:
        return stripped
    cut = stripped[:max_len]
    last_space = cut.rfind(" ")
    if last_space >= 40:
        cut = cut[:last_space]
    candidate = cut.strip()
    if candidate and candidate in content_redacted:
        return candidate
    return stripped[:max_len]


def _select_verbatim_quotes(
    clusters: list[ThemeClusterResult],
    reviews_by_id: dict[str, PlayStoreReview],
) -> list[dict[str, str]]:
    """Select up to 3 verbatim PII-free quotes linked to real review_ids."""
    quotes: list[dict[str, str]] = []
    used_ids: set[str] = set()
    top_clusters = [c for c in clusters if c.is_top_3] or clusters

    for cluster in top_clusters:
        if len(quotes) >= 3:
            break
        candidates = [
            reviews_by_id[rid]
            for rid in cluster.supporting_review_ids
            if rid in reviews_by_id and rid not in used_ids
        ]
        candidates.sort(key=lambda r: (r.rating, -r.thumbs_up_count, -len(r.content_redacted)))
        for rev in candidates:
            slice_text = _exact_verbatim_slice(rev.content_redacted)
            if (
                slice_text
                and slice_text in rev.content_redacted
                and not scan_and_redact_pii(slice_text).has_pii
            ):
                quotes.append(
                    {
                        "review_id": rev.id,
                        "quote": slice_text,
                        "theme": cluster.theme_name,
                    }
                )
                used_ids.add(rev.id)
                break

    if len(quotes) < 3:
        remaining = [rev for rid, rev in reviews_by_id.items() if rid not in used_ids]
        remaining.sort(key=lambda r: (r.rating, -r.thumbs_up_count))
        for rev in remaining:
            if len(quotes) >= 3:
                break
            slice_text = _exact_verbatim_slice(rev.content_redacted)
            if (
                slice_text
                and slice_text in rev.content_redacted
                and not scan_and_redact_pii(slice_text).has_pii
            ):
                quotes.append(
                    {
                        "review_id": rev.id,
                        "quote": slice_text,
                        "theme": "General Feedback",
                    }
                )
                used_ids.add(rev.id)

    return quotes


def _build_action_ideas(
    clusters: list[ThemeClusterResult],
    *,
    is_sparse: bool,
) -> list[str]:
    top_clusters = [c for c in clusters if c.is_top_3] or clusters
    ideas: list[str] = [c.action_idea for c in top_clusters[:3]]
    fallback_pool = [
        "Publish an in-app mutual fund fee & exit load calculator linked to AMC factsheets.",
        "Add proactive KYC and SIP allotment status notifications inside the Groww orders tab.",
        "Highlight Direct Plan zero-commission benefits alongside AMFI investor education links.",
    ]
    if not is_sparse:
        for fallback in fallback_pool:
            if len(ideas) >= 3:
                break
            if fallback not in ideas:
                ideas.append(fallback)
    return ideas[:3]


def _format_deterministic_pulse(
    *,
    week_start: datetime,
    week_end: datetime,
    raw_count: int,
    unique_count: int,
    clusters: list[ThemeClusterResult],
    quotes: list[dict[str, str]],
    action_ideas: list[str],
    is_sparse: bool,
    max_words: int,
) -> str:
    top_clusters = [c for c in clusters if c.is_top_3] or clusters
    sparse_tag = " [Low-sample batch]" if is_sparse else ""
    surfaced_count = sum(len(c.matched_signal_ids) for c in clusters)
    signal_banner = (
        f" Escalated >=5x/wk support signals: {surfaced_count}." if surfaced_count > 0 else ""
    )
    lines: list[str] = [
        (
            f"Weekly Product Pulse ({week_start.strftime('%Y-%m-%d')} to "
            f"{week_end.strftime('%Y-%m-%d')}){sparse_tag}"
        ),
        f"Analyzed {unique_count} unique reviews ({raw_count} raw).{signal_banner}",
        "Top Themes:",
    ]
    for idx, cluster in enumerate(top_clusters, start=1):
        lines.append(
            f"{idx}. {cluster.theme_name} ({cluster.review_count} reviews): "
            f"{cluster.confusion_summary}"
        )
    lines.append("Verbatim Quotes:")
    for item in quotes:
        lines.append(f'- [ref:{item["review_id"][:8]}] "{item["quote"]}"')
    lines.append("Action Ideas:")
    for idx, idea in enumerate(action_ideas, start=1):
        lines.append(f"{idx}. {idea}")

    rendered = "\n".join(lines)
    words = rendered.split()
    if len(words) <= max_words:
        return rendered

    # Compact cleanly without dropping required themes, quotes, or action ideas.
    compact_lines: list[str] = [
        (
            f"Weekly Pulse ({week_start.strftime('%Y-%m-%d')}..{week_end.strftime('%Y-%m-%d')})"
            f"{sparse_tag}: {unique_count} unique/{raw_count} raw reviews."
        ),
        "Themes: " + "; ".join(f"{c.theme_name} ({c.review_count})" for c in top_clusters),
        "Quotes: "
        + " | ".join(
            f'[ref:{q["review_id"][:8]}] "{_exact_verbatim_slice(q["quote"], 70)}"' for q in quotes
        ),
        "Actions: " + " | ".join(f"{i}. {a}" for i, a in enumerate(action_ideas, start=1)),
    ]
    compact = "\n".join(compact_lines)
    compact_words = compact.split()
    if len(compact_words) <= max_words:
        return compact
    return " ".join(compact_words[:max_words])


def _try_llm_pulse(
    *,
    settings: Settings,
    week_start: datetime,
    week_end: datetime,
    unique_count: int,
    clusters: list[ThemeClusterResult],
    quotes: list[dict[str, str]],
    action_ideas: list[str],
    validation_errors: tuple[str, ...],
) -> str | None:
    if not has_llm_credentials(settings):
        return None
    top_clusters = [c for c in clusters if c.is_top_3] or clusters
    surfaced_count = sum(len(c.matched_signal_ids) for c in clusters)
    payload = {
        "window": f"{week_start.strftime('%Y-%m-%d')} to {week_end.strftime('%Y-%m-%d')}",
        "unique_reviews": unique_count,
        "escalated_support_signals_count": surfaced_count,
        "themes": [
            {
                "name": c.theme_name,
                "count": c.review_count,
                "confusion": c.confusion_summary,
            }
            for c in top_clusters
        ],
        "quotes": quotes,
        "action_ideas": action_ideas,
        "previous_validation_errors": list(validation_errors),
    }
    return call_chat_completion(
        settings=settings,
        system_prompt=(
            "Write a concise Weekly Product Pulse strictly under 220 words. "
            "Include the top themes, exact verbatim quotes with review IDs, and "
            "action ideas. If escalated_support_signals_count > 0, include the exact text "
            "'Escalated >=5x/wk support signals: <N>.' Never alter quote text and never include "
            "PII."
        ),
        user_prompt=json.dumps(payload, ensure_ascii=False),
        max_tokens=700,
    )


def synthesize_pulse(
    *,
    week_start: datetime,
    week_end: datetime,
    raw_count: int,
    unique_count: int,
    clusters: list[ThemeClusterResult],
    reviews_by_id: dict[str, PlayStoreReview],
    settings: Settings | None = None,
) -> PulseSynthesisResult:
    """Synthesize and validate a <=250-word Weekly Product Pulse with bounded retries."""
    active_settings = settings or get_settings()
    top_clusters = [c for c in clusters if c.is_top_3] or clusters
    top_theme_names = [c.theme_name for c in top_clusters]
    is_sparse = unique_count < 10 or len(top_theme_names) < 3 or len(reviews_by_id) < 3

    quotes = _select_verbatim_quotes(clusters, reviews_by_id)
    action_ideas = _build_action_ideas(clusters, is_sparse=is_sparse)
    review_texts_by_id = {rid: r.content_redacted for rid, r in reviews_by_id.items()}

    validator = PulseValidator(settings=active_settings)
    last_errors: tuple[str, ...] = ()
    pulse_markdown = ""
    flags: list[str] = (
        ["Flagged: Low sample size batch (<10 reviews or <3 themes)."] if is_sparse else []
    )

    for attempt in range(3):
        candidate = None
        if attempt < 2 and has_llm_credentials(active_settings):
            candidate = _try_llm_pulse(
                settings=active_settings,
                week_start=week_start,
                week_end=week_end,
                unique_count=unique_count,
                clusters=clusters,
                quotes=quotes,
                action_ideas=action_ideas,
                validation_errors=last_errors,
            )
        if not candidate:
            candidate = _format_deterministic_pulse(
                week_start=week_start,
                week_end=week_end,
                raw_count=raw_count,
                unique_count=unique_count,
                clusters=clusters,
                quotes=quotes,
                action_ideas=action_ideas,
                is_sparse=is_sparse,
                max_words=active_settings.MAX_PULSE_WORDS,
            )
        result = validator.validate(
            pulse_markdown=candidate,
            top_themes=top_theme_names,
            verbatim_quotes=quotes,
            action_ideas=action_ideas,
            review_texts_by_id=review_texts_by_id,
            allow_sparse=is_sparse,
        )
        if result.is_valid:
            pulse_markdown = candidate
            break
        last_errors = result.errors
    else:
        pulse_markdown = _format_deterministic_pulse(
            week_start=week_start,
            week_end=week_end,
            raw_count=raw_count,
            unique_count=unique_count,
            clusters=clusters,
            quotes=quotes,
            action_ideas=action_ideas,
            is_sparse=is_sparse,
            max_words=active_settings.MAX_PULSE_WORDS,
        )
        fallback_check = validator.validate(
            pulse_markdown=pulse_markdown,
            top_themes=top_theme_names,
            verbatim_quotes=quotes,
            action_ideas=action_ideas,
            review_texts_by_id=review_texts_by_id,
            allow_sparse=is_sparse,
        )
        if not fallback_check.is_valid:
            flags.extend(fallback_check.errors)

    return PulseSynthesisResult(
        pulse_markdown=pulse_markdown,
        top_themes=tuple(top_theme_names),
        verbatim_quotes=tuple(quotes),
        action_ideas=tuple(action_ideas),
        is_sparse=is_sparse,
        validation_flags=tuple(flags),
    )


def _select_official_sources_for_theme(
    session: Session,
    target_cluster: ThemeClusterResult,
) -> tuple[list[str], list[str], set[str]]:
    """Retrieve grounded snippets and 2 official URLs from source_registry."""
    sources = list(session.scalars(select(SourceRegistry)).all())
    if len(sources) < 2:
        sources = sync_allowlist_registry(session)

    registered_urls = {s.url for s in sources}
    query_text = f"{target_cluster.theme_name} {target_cluster.confusion_summary}"
    query_vec = deterministic_embedding(query_text)
    query_terms = set(re.findall(r"[a-z0-9]{3,}", query_text.lower()))

    chunk_rows = session.execute(
        select(OfficialCorpusChunk, SourceRegistry).join(
            SourceRegistry, OfficialCorpusChunk.source_id == SourceRegistry.id
        )
    ).all()

    scored_urls: dict[str, float] = {s.url: 0.0 for s in sources}
    scored_snippets: list[tuple[float, str, str]] = []

    known_hdfc_schemes = (
        "HDFC Flexi Cap Fund",
        "HDFC Mid-Cap Opportunities Fund",
        "HDFC Small Cap Fund",
        "HDFC Nifty 50 Index Fund",
        "HDFC NIFTY Next 50 Index Fund",
    )
    target_schemes = {s.lower() for s in known_hdfc_schemes if s.lower() in query_text.lower()}

    for chunk, source in chunk_rows:
        if target_schemes and chunk.scheme_name and chunk.scheme_name.lower() not in target_schemes:
            continue
        chunk_terms = set(re.findall(r"[a-z0-9]{3,}", chunk.chunk_text.lower()))
        kw_overlap = len(query_terms & chunk_terms) / max(1, len(query_terms))
        emb = (
            list(chunk.embedding) if chunk.embedding else deterministic_embedding(chunk.chunk_text)
        )
        cos = max(0.0, _cosine_similarity(query_vec, emb))
        score = (0.55 * cos) + (0.45 * kw_overlap)
        if chunk.plan_type == "Direct":
            score += 0.1
        if target_schemes and chunk.scheme_name and chunk.scheme_name.lower() in target_schemes:
            score += 0.6
        if score > scored_urls.get(source.url, 0.0):
            scored_urls[source.url] = score
        scored_snippets.append((score, source.url, chunk.chunk_text))

    for source in sources:
        claims_text = " ".join(str(c) for c in (source.extracted_claims or []))
        base_text = f"{source.publisher} {source.scheme_name or ''} {source.doc_type} {claims_text}"
        base_terms = set(re.findall(r"[a-z0-9]{3,}", base_text.lower()))
        overlap = len(query_terms & base_terms) / max(1, len(query_terms))
        if source.publisher == "Groww" and "kyc" in query_text.lower():
            overlap += 0.35
        if source.publisher in {"AMC", "AMFI"} and any(
            k in query_text.lower() for k in ("fee", "expense", "exit", "pricing", "sip")
        ):
            overlap += 0.3
        scored_urls[source.url] = max(scored_urls.get(source.url, 0.0), overlap)

    ranked_urls = sorted(scored_urls.items(), key=lambda item: item[1], reverse=True)
    selected_links = [url for url, _ in ranked_urls[:2]]

    scored_snippets.sort(key=lambda item: item[0], reverse=True)
    snippets: list[str] = []
    for chunk_score, _url, text in scored_snippets[:4]:
        if chunk_score >= 0 and text not in snippets:
            snippets.append(text)
    if not snippets:
        for source in sources:
            if source.url in selected_links:
                for claim in source.extracted_claims or []:
                    snippets.append(str(claim))

    return selected_links, snippets, registered_urls


def _deterministic_explainer_bullets(
    target_cluster: ThemeClusterResult,
    snippets: list[str],
    max_bullets: int,
) -> list[str]:
    bullets: list[str] = []
    seen: set[str] = set()
    for snippet in snippets:
        for raw_sentence in re.split(r"(?<=[.!?])\s+", snippet.strip()):
            cleaned = re.sub(r"^\s*[-*+\d.)]+\s*", "", raw_sentence).strip()
            if len(cleaned) < 20 or cleaned.lower() in seen:
                continue
            seen.add(cleaned.lower())
            bullets.append(cleaned[:180])
            if len(bullets) >= max_bullets - 1:
                break
        if len(bullets) >= max_bullets - 1:
            break

    if not bullets:
        bullets = [
            f"Official scheme and platform documentation governs {target_cluster.theme_name}.",
            "Groww offers Direct Plan mutual funds with zero platform commission.",
            "Expense ratios, exit loads, and KYC rules follow AMC SIDs and SEBI/AMFI guidelines.",
        ]
    if len(bullets) < max_bullets:
        bullets.append(
            "Verify scheme-specific terms in the official AMC SID/Factsheet or Groww Help links."
        )
    return bullets[:max_bullets]


def _try_llm_explainer(
    *,
    settings: Settings,
    target_cluster: ThemeClusterResult,
    snippets: list[str],
    official_links: list[str],
    validation_errors: tuple[str, ...],
) -> list[str] | None:
    if not has_llm_credentials(settings) or not snippets:
        return None
    raw = call_chat_completion(
        settings=settings,
        system_prompt=(
            "Generate a JSON object {'bullets': [...]} with 3 to 6 facts-only bullets "
            "addressing the customer confusion using ONLY the provided evidence. "
            "No investment advice, no return predictions, no nested sub-bullets."
        ),
        user_prompt=json.dumps(
            {
                "theme": target_cluster.theme_name,
                "confusion": target_cluster.confusion_summary,
                "evidence": snippets[:4],
                "official_links": official_links,
                "previous_errors": list(validation_errors),
            },
            ensure_ascii=False,
        ),
        max_tokens=700,
        json_mode=True,
    )
    if not raw:
        return None
    parsed = parse_llm_json_object(raw)
    if not parsed:
        return None
    items = parsed.get("bullets", [])
    if isinstance(items, list):
        cleaned = [str(b).strip() for b in items if str(b).strip()]
        return cleaned or None
    return None


def generate_explainer(
    session: Session,
    *,
    clusters: list[ThemeClusterResult],
    settings: Settings | None = None,
) -> ExplainerDraftResult:
    """Generate a facts-only Canonical Explainer (<=6 bullets, 2 official links) or N/A."""
    active_settings = settings or get_settings()
    groundable_clusters = [c for c in clusters if c.groundable]

    if not groundable_clusters:
        return ExplainerDraftResult(
            applicable=False,
            title="Technical Stability Triage (No Official MF Explainer Applicable)",
            bullets=(
                "Reported reviews describe technical app crashes/freezes with no MF/KYC doc gap.",
            ),
            official_links=(),
            target_theme=clusters[0].theme_name if clusters else "Onboarding & App UX",
            validation_flags=("Explainer marked not_applicable for pure technical crash batch.",),
        )

    target = next(
        (c for c in groundable_clusters if c.matched_signal_ids),
        groundable_clusters[0],
    )
    signal_topic: str | None = None
    if target.matched_signal_ids:
        matched_sigs = list(
            session.scalars(
                select(RecurringQuerySignal).where(
                    RecurringQuerySignal.id.in_(list(target.matched_signal_ids))
                )
            ).all()
        )
        if matched_sigs:
            signal_topic = matched_sigs[0].canonical_topic
            target = ThemeClusterResult(
                theme_name=target.theme_name,
                review_count=target.review_count,
                negative_count=target.negative_count,
                is_top_3=target.is_top_3,
                groundable=target.groundable,
                confusion_summary=f"{target.confusion_summary} ({signal_topic})".strip(),
                supporting_review_ids=target.supporting_review_ids,
                action_idea=target.action_idea,
                matched_signal_ids=target.matched_signal_ids,
            )
    official_links, snippets, registered_urls = _select_official_sources_for_theme(session, target)
    allowlist = SourceAllowlistValidator(
        registered_urls=registered_urls,
        settings=active_settings,
    )
    validator = ExplainerValidator(allowlist=allowlist, settings=active_settings)

    last_errors: tuple[str, ...] = ()
    chosen_bullets: list[str] = []
    flags: list[str] = []

    for attempt in range(3):
        candidate: list[str] | None = None
        if attempt < 2 and has_llm_credentials(active_settings):
            candidate = _try_llm_explainer(
                settings=active_settings,
                target_cluster=target,
                snippets=snippets,
                official_links=official_links,
                validation_errors=last_errors,
            )
        if not candidate:
            candidate = _deterministic_explainer_bullets(
                target, snippets, active_settings.MAX_EXPLAINER_BULLETS
            )

        res = validator.validate(bullets=candidate, official_links=official_links)
        if res.is_valid:
            chosen_bullets = candidate
            break
        last_errors = res.errors
    else:
        chosen_bullets = _deterministic_explainer_bullets(
            target, snippets, active_settings.MAX_EXPLAINER_BULLETS
        )
        fallback_res = validator.validate(bullets=chosen_bullets, official_links=official_links)
        if not fallback_res.is_valid:
            flags.extend(fallback_res.errors)

    explainer_title = (
        f"Canonical Explainer: {signal_topic}"
        if signal_topic
        else f"Canonical Explainer: {target.theme_name}"
    )
    return ExplainerDraftResult(
        applicable=True,
        title=explainer_title[:255],
        bullets=tuple(chosen_bullets),
        official_links=tuple(official_links),
        target_theme=target.theme_name,
        validation_flags=tuple(flags),
    )


def build_pulse_graph(
    session: Session,
    *,
    settings: Settings | None = None,
) -> Any:
    """Compile the LangGraph pipeline for Workflow 1 up to approval staging."""
    active_settings = settings or get_settings()

    def theme_clusterer_node(state: PulseGraphState) -> PulseGraphState:
        reviews, w_start, w_end = load_batch_reviews(
            session,
            batch_id=state.get("batch_id"),
            week_start=state.get("week_start"),
            week_end=state.get("week_end"),
        )
        clusters, deduped, raw_count, unique_count, signal_ids = cluster_reviews(session, reviews)
        reviews_by_id = {r.id: r for r in deduped}
        is_sparse = unique_count < 10 or len([c for c in clusters if c.is_top_3]) < 3
        return {
            "week_start": w_start,
            "week_end": w_end,
            "reviews": deduped,
            "review_texts_by_id": {rid: r.content_redacted for rid, r in reviews_by_id.items()},
            "raw_review_count": raw_count,
            "unique_review_count": unique_count,
            "is_sparse": is_sparse,
            "recurring_signal_ids": signal_ids,
            "clusters": clusters,
        }

    def pulse_synthesizer_node(state: PulseGraphState) -> PulseGraphState:
        reviews = state.get("reviews", [])
        clusters = state.get("clusters", [])
        w_start = state.get("week_start")
        w_end = state.get("week_end")
        if not reviews or not clusters or w_start is None or w_end is None:
            raise RuntimeError("Missing clustering outputs in PulseGraphState.")

        synthesis = synthesize_pulse(
            week_start=w_start,
            week_end=w_end,
            raw_count=state.get("raw_review_count", len(reviews)),
            unique_count=state.get("unique_review_count", len(reviews)),
            clusters=clusters,
            reviews_by_id={r.id: r for r in reviews},
            settings=active_settings,
        )
        return {"pulse_synthesis": synthesis}

    def explainer_generator_node(state: PulseGraphState) -> PulseGraphState:
        clusters = state.get("clusters", [])
        if not clusters:
            raise RuntimeError("Missing clusters for explainer generation.")
        draft = generate_explainer(session, clusters=clusters, settings=active_settings)
        return {"explainer_draft": draft}

    graph = StateGraph(PulseGraphState)
    graph.add_node("theme_clusterer", theme_clusterer_node)
    graph.add_node("pulse_synthesizer", pulse_synthesizer_node)
    graph.add_node("explainer_generator", explainer_generator_node)
    graph.add_edge(START, "theme_clusterer")
    graph.add_edge("theme_clusterer", "pulse_synthesizer")
    graph.add_edge("pulse_synthesizer", "explainer_generator")
    graph.add_edge("explainer_generator", END)
    return graph.compile()


def run_weekly_pulse_workflow(
    session: Session,
    *,
    batch_id: str | None = None,
    week_start: datetime | None = None,
    week_end: datetime | None = None,
    settings: Settings | None = None,
) -> WeeklyPulseRunResult:
    """Execute Workflow 1 end-to-end and stage independent pending MCP approval actions."""
    active_settings = settings or get_settings()
    compiled = build_pulse_graph(session, settings=active_settings)

    initial_state: PulseGraphState = {}
    if batch_id is not None:
        initial_state["batch_id"] = batch_id
    if week_start is not None:
        initial_state["week_start"] = week_start
    if week_end is not None:
        initial_state["week_end"] = week_end

    final_state = cast(PulseGraphState, compiled.invoke(initial_state))
    clusters = final_state.get("clusters", [])
    synthesis = final_state.get("pulse_synthesis")
    explainer_draft = final_state.get("explainer_draft")
    w_start = final_state.get("week_start")
    w_end = final_state.get("week_end")

    if synthesis is None or explainer_draft is None or w_start is None or w_end is None:
        raise RuntimeError("Workflow 1 graph finished without complete synthesis outputs.")

    pulse = WeeklyPulse(
        week_start=w_start,
        week_end=w_end,
        pulse_markdown=synthesis.pulse_markdown,
        verbatim_quotes=[dict(q) for q in synthesis.verbatim_quotes],
        action_ideas=list(synthesis.action_ideas),
        recurring_signal_ids=list(final_state.get("recurring_signal_ids", [])),
        status="pending_approval",
    )
    session.add(pulse)
    session.flush()

    theme_rows: list[ReviewTheme] = []
    for cluster in clusters:
        theme_row = ReviewTheme(
            pulse_id=pulse.id,
            theme_name=cluster.theme_name,
            review_count=cluster.review_count,
            is_top_3=cluster.is_top_3,
            confusion_summary=cluster.confusion_summary,
            supporting_review_ids=list(cluster.supporting_review_ids),
        )
        session.add(theme_row)
        theme_rows.append(theme_row)

    signal_ids = final_state.get("recurring_signal_ids", [])
    if signal_ids:
        for sig in session.scalars(
            select(RecurringQuerySignal).where(RecurringQuerySignal.id.in_(signal_ids))
        ).all():
            sig.surfaced_in_pulse_id = pulse.id

    explainer = CanonicalExplainer(
        pulse_id=pulse.id,
        title=explainer_draft.title,
        bullets=list(explainer_draft.bullets),
        official_links=list(explainer_draft.official_links),
        approval_status="draft" if explainer_draft.applicable else "not_applicable",
    )
    session.add(explainer)
    session.flush()

    staged_actions = stage_pulse_approval_actions(
        session,
        pulse=pulse,
        explainer=explainer,
        settings=active_settings,
    )

    record_audit_log(
        session,
        actor="workflow_1_pulse",
        event_type="weekly_pulse_created",
        target_table="weekly_pulses",
        target_id=pulse.id,
        before_state=None,
        after_state={
            "status": pulse.status,
            "theme_count": len(theme_rows),
            "explainer_id": explainer.id,
            "approval_action_ids": [a.id for a in staged_actions],
        },
    )
    session.commit()
    session.refresh(pulse)
    for tr in theme_rows:
        session.refresh(tr)
    session.refresh(explainer)
    for act in staged_actions:
        session.refresh(act)

    return WeeklyPulseRunResult(
        pulse=pulse,
        themes=tuple(theme_rows),
        explainer=explainer,
        approval_actions=tuple(staged_actions),
        raw_review_count=final_state.get("raw_review_count", 0),
        unique_review_count=final_state.get("unique_review_count", 0),
        is_sparse=synthesis.is_sparse,
    )
