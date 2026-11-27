from __future__ import annotations

from datetime import datetime
from typing import Any, TypedDict, cast

from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import Session

from app.agents.agentic_rag import RetrievedEvidence, retrieve_evidence
from app.agents.compliance import ComplianceDraftOutput, review_and_format_draft
from app.agents.llm_client import SupportSynthesizer
from app.agents.orchestrator import OrchestratorDecision, classify_and_route
from app.db.audit import record_audit_log
from app.db.models import CanonicalExplainer, InvestorQuestion, ResponseDraft
from app.guardrails.pii import scan_and_redact_pii
from app.workflows.signal_detector import record_query_signal


class SupportGraphState(TypedDict, total=False):
    """PII-free LangGraph state shared across Orchestrator, Agentic RAG, and Compliance."""

    question: str
    decision: OrchestratorDecision
    evidence: RetrievedEvidence
    draft_output: ComplianceDraftOutput


def build_support_graph(
    session: Session,
    *,
    synthesizer: SupportSynthesizer | None = None,
) -> Any:
    """Compile the 3-agent LangGraph pipeline for Workflow 2."""

    def orchestrator_node(state: SupportGraphState) -> SupportGraphState:
        question = state.get("question", "")
        if not question:
            raise RuntimeError("Missing question in graph state.")
        return {"decision": classify_and_route(question)}

    def agentic_rag_node(state: SupportGraphState) -> SupportGraphState:
        question = state.get("question", "")
        decision = state.get("decision")
        if not question or decision is None:
            raise RuntimeError("Missing question or orchestrator decision in graph state.")
        evidence = retrieve_evidence(
            session,
            question=question,
            decision=decision,
        )
        return {"evidence": evidence}

    def compliance_node(state: SupportGraphState) -> SupportGraphState:
        question = state.get("question", "")
        decision = state.get("decision")
        evidence = state.get("evidence")
        if not question or decision is None or evidence is None:
            raise RuntimeError("Missing question, decision, or evidence in graph state.")
        draft_output = review_and_format_draft(
            session,
            question=question,
            decision=decision,
            evidence=evidence,
            synthesizer=synthesizer,
        )
        return {"draft_output": draft_output}

    graph = StateGraph(SupportGraphState)
    graph.add_node("orchestrator", orchestrator_node)
    graph.add_node("agentic_rag", agentic_rag_node)
    graph.add_node("compliance", compliance_node)
    graph.add_edge(START, "orchestrator")
    graph.add_edge("orchestrator", "agentic_rag")
    graph.add_edge("agentic_rag", "compliance")
    graph.add_edge("compliance", END)
    return graph.compile()


def run_support_workflow(
    session: Session,
    question_text: str,
    *,
    synthesizer: SupportSynthesizer | None = None,
    received_at: datetime | None = None,
) -> tuple[InvestorQuestion, ResponseDraft]:
    """Process one investor question through Workflow 2 and stage a pending_review draft."""
    scan = scan_and_redact_pii(question_text)
    if scan.has_pii:
        raise ValueError("Refused: PII detected in support workflow input.")

    clean_question = scan.redacted_text.strip()
    compiled = build_support_graph(session, synthesizer=synthesizer)
    final_state = cast(SupportGraphState, compiled.invoke({"question": clean_question}))

    decision = final_state.get("decision")
    draft_output = final_state.get("draft_output")
    if decision is None or draft_output is None:
        raise RuntimeError("Workflow 2 graph completed without decision or draft_output.")

    question_kwargs: dict[str, Any] = {
        "question_redacted": clean_question,
        "pii_detected": False,
        "intent": decision.intent,
        "status": "draft_ready",
    }
    if received_at is not None:
        question_kwargs["received_at"] = received_at
    question_row = InvestorQuestion(**question_kwargs)
    session.add(question_row)
    session.flush()

    signal_result = record_query_signal(session, question=question_row, decision=decision)
    routing_note = draft_output.routing_note
    if signal_result is not None and signal_result.burst_flag:
        routing_note = (
            f"{routing_note} Burst signal note: repeated identical phrasing "
            f"({signal_result.occurrence_count}x/7d)."
        ).strip()

    draft_row = ResponseDraft(
        question_id=question_row.id,
        draft_text=draft_output.draft_text,
        citation_url=draft_output.citation_url,
        last_updated=draft_output.last_updated,
        routing_note=routing_note,
        reviewer_flags=list(draft_output.reviewer_flags),
        reused_explainer_id=draft_output.reused_explainer_id,
        searched_docs=list(draft_output.searched_docs),
        review_status="pending_review",
    )
    session.add(draft_row)

    if draft_output.reused_explainer_id:
        explainer = session.get(CanonicalExplainer, draft_output.reused_explainer_id)
        if explainer is not None:
            explainer.reuse_count += 1

    session.flush()
    record_audit_log(
        session,
        actor="workflow_2_agents",
        event_type="draft_created",
        target_table="response_drafts",
        target_id=draft_row.id,
        before_state=None,
        after_state={
            "review_status": draft_row.review_status,
            "citation_url": draft_row.citation_url,
            "reviewer_flags": draft_row.reviewer_flags,
        },
    )
    session.commit()
    session.refresh(question_row)
    session.refresh(draft_row)
    return question_row, draft_row
