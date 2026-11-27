from __future__ import annotations

import math
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.orchestrator import OrchestratorDecision
from app.db.models import (
    ApprovedCanonicalExplainerChunk,
    CanonicalExplainer,
    OfficialCorpusChunk,
    SourceRegistry,
)
from ingestion.common import deterministic_embedding

_STOPWORDS = {
    "what",
    "which",
    "when",
    "where",
    "with",
    "this",
    "that",
    "from",
    "have",
    "does",
    "will",
    "fund",
    "mutual",
    "hdfc",
    "groww",
    "about",
    "your",
    "please",
    "tell",
    "much",
}


@dataclass(frozen=True, slots=True)
class RetrievedEvidence:
    """Grounded retrieval output produced by Agent 2 (Agentic RAG)."""

    covered: bool
    snippets: tuple[str, ...]
    citation_url: str | None
    reused_explainer_id: str | None
    searched_docs: tuple[str, ...]
    retrieval_notes: str
    educational_url: str | None = None


def _cosine_similarity(vec_a: list[float] | None, vec_b: list[float] | None) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(float(a) * float(b) for a, b in zip(vec_a, vec_b, strict=False))
    norm_a = math.sqrt(sum(float(a) * float(a) for a in vec_a))
    norm_b = math.sqrt(sum(float(b) * float(b) for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _keyword_score(query: str, text: str) -> float:
    q_terms = {t for t in re.findall(r"[a-z0-9]{3,}", query.lower()) if t not in _STOPWORDS}
    if not q_terms:
        q_terms = set(re.findall(r"[a-z0-9]{2,}", query.lower()))
    if not q_terms:
        return 0.0
    t_terms = set(re.findall(r"[a-z0-9]{2,}", text.lower()))
    return len(q_terms & t_terms) / len(q_terms)


def _hybrid_score(
    query: str,
    query_vec: list[float],
    chunk_text: str,
    chunk_vec: list[float] | None,
    *,
    plan_boost: float = 0.0,
) -> float:
    cos = max(0.0, _cosine_similarity(query_vec, chunk_vec))
    kw = _keyword_score(query, chunk_text)
    return (0.55 * cos) + (0.45 * kw) + plan_boost


def _lookup_educational_url(session: Session) -> str | None:
    """Return an official SEBI/AMFI/Groww educational URL when available in source_registry."""
    for publisher in ("AMFI", "SEBI", "Groww", "AMC"):
        row = session.scalar(
            select(SourceRegistry).where(SourceRegistry.publisher == publisher).limit(1)
        )
        if row is not None:
            return row.url
    return None


def retrieve_evidence(
    session: Session,
    *,
    question: str,
    decision: OrchestratorDecision,
) -> RetrievedEvidence:
    """Execute dynamic retrieval: Canonical Explainers first, then Official Corpus."""
    if decision.scope == "prohibited":
        edu_url = _lookup_educational_url(session)
        searched = (edu_url,) if edu_url else ()
        return RetrievedEvidence(
            covered=False,
            snippets=(),
            citation_url=None,
            reused_explainer_id=None,
            searched_docs=searched,
            retrieval_notes=(
                "Prohibited scope: skipped factual RAG; looked up educational link only."
            ),
            educational_url=edu_url,
        )

    searched_docs: list[str] = []
    seen_docs: set[str] = set()

    def _track_doc(url: str) -> None:
        if url not in seen_docs:
            seen_docs.add(url)
            searched_docs.append(url)

    query_vec = deterministic_embedding(question)

    # Step 1: Priority check against human-approved Canonical Explainers ONLY (WF3-04).
    explainer_rows = session.execute(
        select(ApprovedCanonicalExplainerChunk, CanonicalExplainer)
        .join(
            CanonicalExplainer,
            ApprovedCanonicalExplainerChunk.explainer_id == CanonicalExplainer.id,
        )
        .where(CanonicalExplainer.approval_status == "approved")
    ).all()

    best_explainer_score = 0.0
    best_explainer_match: tuple[ApprovedCanonicalExplainerChunk, CanonicalExplainer] | None = None
    for chunk_row, explainer_row in explainer_rows:
        for link in chunk_row.official_links or []:
            _track_doc(str(link))
        explainer_full_text = f"{explainer_row.title} {chunk_row.chunk_text}"
        if decision.scheme_names:
            lowered_exp = explainer_full_text.lower()
            # Prevent cross-scheme false reuse when explainer names a different HDFC scheme.
            mentions_other_hdfc = "hdfc" in lowered_exp and not any(
                s.lower() in lowered_exp for s in decision.scheme_names
            )
            if mentions_other_hdfc:
                continue
        score = _hybrid_score(
            question,
            query_vec,
            explainer_full_text,
            list(chunk_row.embedding) if chunk_row.embedding else None,
        )
        if score > best_explainer_score:
            best_explainer_score = score
            best_explainer_match = (chunk_row, explainer_row)

    if best_explainer_match is not None and best_explainer_score >= 0.35:
        chunk_row, explainer_row = best_explainer_match
        links = [str(u) for u in (explainer_row.official_links or [])]
        primary_link = links[0] if links else _lookup_educational_url(session)
        return RetrievedEvidence(
            covered=True,
            snippets=(chunk_row.chunk_text,),
            citation_url=primary_link,
            reused_explainer_id=explainer_row.id,
            searched_docs=tuple(searched_docs),
            retrieval_notes=f"Reused approved canonical explainer '{explainer_row.title}'.",
        )

    # Step 2: Dynamic retrieval over Official Corpus (Hop 1: scheme, Hop 2: broad/platform).
    prefers_regular = "regular plan" in question.lower()
    all_chunks = session.execute(
        select(OfficialCorpusChunk, SourceRegistry)
        .join(SourceRegistry, OfficialCorpusChunk.source_id == SourceRegistry.id)
        .where(SourceRegistry.fetch_status.in_(("ok", "refresh_failed")))
    ).all()

    for chunk_row, _source_row in all_chunks:
        _track_doc(chunk_row.url)

    if decision.scope == "out_of_scope" and not decision.scheme_names:
        # Unsupported AMC/topic: require literal overlap on rare non-generic query terms.
        return RetrievedEvidence(
            covered=False,
            snippets=(),
            citation_url=None,
            reused_explainer_id=None,
            searched_docs=tuple(searched_docs),
            retrieval_notes=(
                "Query topic falls outside the verified 5-scheme HDFC/Groww/AMFI/SEBI corpus."
            ),
        )

    ranked_hits: list[tuple[float, OfficialCorpusChunk, SourceRegistry]] = []
    sub_queries = decision.sub_queries or (question,)

    for hop_idx in range(2):
        candidate_pool = all_chunks
        if hop_idx == 0 and decision.scheme_names:
            filtered = [pair for pair in all_chunks if pair[0].scheme_name in decision.scheme_names]
            if filtered:
                candidate_pool = filtered

        is_scheme_or_plan_query = bool(decision.scheme_names) or any(
            kw in question.lower()
            for kw in ("direct", "regular", "plan", "expense ratio", "exit load")
        )
        prefers_groww_docs = not decision.scheme_names and (
            "groww" in question.lower() or decision.intent == "kyc"
        )

        for sub_q in sub_queries:
            sub_vec = deterministic_embedding(sub_q)
            for chunk_row, source_row in candidate_pool:
                plan_boost = 0.0
                if is_scheme_or_plan_query:
                    if not prefers_regular:
                        if chunk_row.plan_type == "Direct":
                            plan_boost = 0.25
                        elif chunk_row.plan_type == "Regular":
                            plan_boost = -0.15
                    elif chunk_row.plan_type == "Regular":
                        plan_boost = 0.25
                if prefers_groww_docs and source_row.publisher == "Groww":
                    plan_boost += 0.30
                elif source_row.publisher == "AMC" and is_scheme_or_plan_query:
                    plan_boost += 0.03

                score = _hybrid_score(
                    sub_q,
                    sub_vec,
                    chunk_row.chunk_text,
                    list(chunk_row.embedding) if chunk_row.embedding else None,
                    plan_boost=plan_boost,
                )
                ranked_hits.append((score, chunk_row, source_row))

        ranked_hits.sort(key=lambda item: item[0], reverse=True)
        if ranked_hits and ranked_hits[0][0] >= 0.30:
            break

    if not ranked_hits or ranked_hits[0][0] < 0.22:
        return RetrievedEvidence(
            covered=False,
            snippets=(),
            citation_url=None,
            reused_explainer_id=None,
            searched_docs=tuple(searched_docs),
            retrieval_notes="Insufficient verified evidence after dynamic 2-hop retrieval.",
        )

    top_hits = ranked_hits[:3]
    primary_url = top_hits[0][1].url
    snippets = tuple(hit[1].chunk_text for hit in top_hits)
    source_urls_hit = {hit[1].url for hit in top_hits}
    conflict_note = (
        " Multiple official sources consulted; AMC scheme source prioritized."
        if len(source_urls_hit) > 1
        else ""
    )

    return RetrievedEvidence(
        covered=True,
        snippets=snippets,
        citation_url=primary_url,
        reused_explainer_id=None,
        searched_docs=tuple(searched_docs),
        retrieval_notes=(
            f"Retrieved {len(top_hits)} official chunks "
            f"(top score={top_hits[0][0]:.2f}).{conflict_note}"
        ),
    )
