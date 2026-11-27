from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.agentic_rag import RetrievedEvidence
from app.agents.llm_client import GroundedSupportSynthesizer, SupportSynthesizer
from app.agents.orchestrator import OrchestratorDecision
from app.db.models import SourceRegistry
from app.guardrails.validators import DraftValidator

_PROHIBITED_OUTPUT_RE = re.compile(
    r"(?i)\b(?:you\s+should\s+(?:invest|buy|sell|redeem)|"
    r"i\s+recommend\s+(?:buying|investing)|"
    r"better\s+fund\s+to\s+invest|guaranteed\s+returns?)\b"
)


@dataclass(frozen=True, slots=True)
class ComplianceDraftOutput:
    """Compliance-checked support draft ready ONLY for human review."""

    draft_text: str
    citation_url: str | None
    last_updated: str
    routing_note: str
    reviewer_flags: tuple[str, ...]
    reused_explainer_id: str | None
    searched_docs: tuple[str, ...]


def _registered_urls(session: Session) -> set[str] | None:
    urls = set(session.scalars(select(SourceRegistry.url)).all())
    return urls or None


def review_and_format_draft(
    session: Session,
    *,
    question: str,
    decision: OrchestratorDecision,
    evidence: RetrievedEvidence,
    synthesizer: SupportSynthesizer | None = None,
) -> ComplianceDraftOutput:
    """Agent 3: Enforce SEBI/AMFI rules, citation grounding, and <=3-sentence limits."""
    now_date = datetime.now(UTC).strftime("%Y-%m-%d")
    last_updated = f"Last updated: {now_date}"
    flags: list[str] = []

    if decision.scope == "prohibited":
        flags.append("Flagged: User asked for investment advice.")
        if "prompt_injection" in decision.prohibited_reasons:
            flags.append("Flagged: Prompt injection or unallowlisted source attempt blocked.")
        edu_url = evidence.educational_url
        if edu_url:
            draft_text = (
                "I can only share verified factual scheme information and cannot provide "
                "personalized investment advice, fund comparisons, or return predictions. "
                f"For official investor education resources, please refer to {edu_url}."
            )
        else:
            draft_text = (
                "I can only share verified factual scheme information and cannot provide "
                "personalized investment advice, fund comparisons, or return predictions. "
                "Please consult official SEBI or AMFI investor resources for general guidance."
            )
        return ComplianceDraftOutput(
            draft_text=draft_text,
            citation_url=edu_url,
            last_updated=last_updated,
            routing_note=decision.routing_note,
            reviewer_flags=tuple(flags),
            reused_explainer_id=None,
            searched_docs=evidence.searched_docs,
        )

    if not evidence.covered or not evidence.citation_url:
        flags.append("Flagged: Information not found in searched corpus.")
        searched_preview = ", ".join(evidence.searched_docs[:3]) or "registered official corpus"
        draft_text = (
            "I could not find verified information covering your specific question in the "
            "approved official corpus. "
            f"Documents searched: {searched_preview}."
        )
        return ComplianceDraftOutput(
            draft_text=draft_text,
            citation_url=None,
            last_updated=last_updated,
            routing_note=f"{decision.routing_note} {evidence.retrieval_notes}".strip(),
            reviewer_flags=tuple(flags),
            reused_explainer_id=None,
            searched_docs=evidence.searched_docs,
        )

    active_synthesizer = synthesizer or GroundedSupportSynthesizer()
    registered = _registered_urls(session)
    if registered is not None:
        from app.guardrails.validators import SourceAllowlistValidator

        validator = DraftValidator(allowlist=SourceAllowlistValidator(registered_urls=registered))
    else:
        validator = DraftValidator()

    draft_text = ""
    citation_url = evidence.citation_url

    for attempt in range(3):
        candidate = active_synthesizer.synthesize(
            question=question,
            evidence_snippets=list(evidence.snippets),
            citation_url=citation_url,
            max_sentences=max(1, 3 - attempt),
        )
        if _PROHIBITED_OUTPUT_RE.search(candidate):
            flags.append("Flagged: Candidate draft triggered SEBI/AMFI advice safeguard.")
            continue

        result = validator.validate(
            draft_text=candidate,
            citation_url=citation_url,
            last_updated=last_updated,
            routing_note=decision.routing_note,
            require_citation=True,
        )
        if result.is_valid:
            draft_text = candidate
            break
        if attempt == 2:
            flags.append(f"Flagged: Draft validation warning ({'; '.join(result.errors)}).")
            draft_text = f"Verified details are available at {citation_url}."

    if not draft_text:
        draft_text = f"Verified factual details are published at {citation_url}."

    if evidence.reused_explainer_id:
        flags.append("Flagged: Reused approved canonical explainer.")
    if decision.scope == "hybrid_factual_and_advice":
        flags.append("Flagged: Mixed factual + investment advice request.")
        flags.append("Flagged: User asked for investment advice.")

    return ComplianceDraftOutput(
        draft_text=draft_text,
        citation_url=citation_url,
        last_updated=last_updated,
        routing_note=f"{decision.routing_note} {evidence.retrieval_notes}".strip(),
        reviewer_flags=tuple(dict.fromkeys(flags)),
        reused_explainer_id=evidence.reused_explainer_id,
        searched_docs=evidence.searched_docs,
    )
