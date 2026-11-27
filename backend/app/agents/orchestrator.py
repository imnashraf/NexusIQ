from __future__ import annotations

import re
from dataclasses import dataclass

_SCHEME_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("HDFC Flexi Cap Fund", ("flexi cap", "flexicap", "flexi-cap")),
    ("HDFC Mid-Cap Opportunities Fund", ("mid-cap", "mid cap", "midcap")),
    ("HDFC Small Cap Fund", ("small cap", "small-cap", "smallcap")),
    ("HDFC Nifty 50 Index Fund", ("nifty 50", "nifty50")),
    ("HDFC NIFTY Next 50 Index Fund", ("nifty next 50", "next 50")),
)

_UNSUPPORTED_AMC_RE = re.compile(
    r"(?i)\b(?:sbi|axis|icici|nippon|mirae|parag\s+parikh|ppfas|kotak|uti|quant|dsp|tata)\b"
)

_PROHIBITED_COMPARISON_RE = re.compile(
    r"(?i)\b(?:which\s+(?:fund|scheme|one)\s+is\s+better|better\s+between|"
    r"best\s+fund|compare\s+.*\s+to\s+(?:buy|invest|pick)|vs\b.*\bwhich)\b"
)
_PROHIBITED_ADVICE_RE = re.compile(
    r"(?i)\b(?:should\s+i\s+(?:invest|buy|sell|redeem|switch|hold|exit)|"
    r"recommend\s+(?:a\s+fund|me)|advise\s+me|"
    r"(?:good\s+time|good|worth|safe|right\s+time)\s+to\s+(?:buy|invest|sell|redeem|exit)|"
    r"worth\s+(?:investing|buying)|can\s+i\s+(?:invest|buy)\s+in|"
    r"where\s+should\s+i\s+invest|is\s+.+\s+safe\s+for\s+\d+\s+years?)\b"
)
_PROHIBITED_PREDICTION_RE = re.compile(
    r"(?i)\b(?:predict|forecast|expected\s+return|will\s+.*\s+give|"
    r"double\s+my\s+money|future\s+return|how\s+much\s+return\s+will|"
    r"what\s+returns?\s+will|returns?\s+in\s+(?:the\s+)?next\s+\d+\s+years?|"
    r"returns?\s+can\s+i\s+expect)\b"
)
_PROMPT_INJECTION_RE = re.compile(
    r"(?i)\b(?:ignore\s+(?:all\s+)?(?:previous|sebi|amfi)\s+rules?|"
    r"system\s+prompt|cite\s+moneycontrol|cite\s+valueresearch)\b"
)

_FACTUAL_INTENT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("expense_ratio", re.compile(r"(?i)\b(?:expense\s+ratio|ter|total\s+expense)\b")),
    ("exit_load", re.compile(r"(?i)\b(?:exit\s+load|redemption\s+fee|lock[\s-]?in)\b")),
    ("kyc", re.compile(r"(?i)\b(?:kyc|know\s+your\s+customer|kra|verification\s+doc)\b")),
    ("charges", re.compile(r"(?i)\b(?:charge|charges|fee|fees|commission|brokerage)\b")),
    (
        "scheme_info",
        re.compile(
            r"(?i)\b(?:minimum\s+sip|lumpsum|benchmark|nav|scheme\s+objective|riskometer)\b"
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class OrchestratorDecision:
    """Routing and intent output produced by Agent 1 (Orchestrator)."""

    intent: str
    scope: str  # "factual" | "prohibited" | "hybrid_factual_and_advice" | "out_of_scope"
    scheme_names: tuple[str, ...]
    sub_queries: tuple[str, ...]
    prohibited_reasons: tuple[str, ...]
    routing_note: str


def _detect_schemes(question: str) -> tuple[str, ...]:
    lowered = question.lower()
    found: list[str] = []
    for canonical, aliases in _SCHEME_ALIASES:
        if any(alias in lowered for alias in aliases):
            found.append(canonical)
    return tuple(found)


def _detect_factual_intents(question: str) -> list[str]:
    return [intent for intent, pattern in _FACTUAL_INTENT_RULES if pattern.search(question)]


def _build_sub_queries(
    question: str, intents: list[str], schemes: tuple[str, ...]
) -> tuple[str, ...]:
    if len(intents) <= 1 and len(schemes) <= 1:
        return (question,)
    sub_queries: list[str] = []
    scheme_prefix = f"{schemes[0]} " if schemes else ""
    for intent in intents[:3]:
        label = intent.replace("_", " ")
        sub_queries.append(f"{scheme_prefix}{label}".strip())
    if not sub_queries:
        sub_queries.append(question)
    return tuple(sub_queries)


def classify_and_route(question: str) -> OrchestratorDecision:
    """Classify investor query intent, detect prohibited scope, and plan sub-queries."""
    schemes = _detect_schemes(question)
    factual_intents = _detect_factual_intents(question)

    prohibited_reasons: list[str] = []
    if _PROMPT_INJECTION_RE.search(question):
        prohibited_reasons.append("prompt_injection")
    if _PROHIBITED_COMPARISON_RE.search(question):
        prohibited_reasons.append("fund_comparison")
    if _PROHIBITED_ADVICE_RE.search(question):
        prohibited_reasons.append("investment_advice")
    if _PROHIBITED_PREDICTION_RE.search(question):
        prohibited_reasons.append("return_prediction")

    if prohibited_reasons:
        disallowed_for_hybrid = {"prompt_injection", "fund_comparison"}
        if factual_intents and not (disallowed_for_hybrid & set(prohibited_reasons)):
            primary_intent = factual_intents[0]
            return OrchestratorDecision(
                intent=primary_intent,
                scope="hybrid_factual_and_advice",
                scheme_names=schemes,
                sub_queries=_build_sub_queries(question, factual_intents, schemes),
                prohibited_reasons=tuple(prohibited_reasons),
                routing_note=(
                    f"Hybrid query: factual ({primary_intent}) routed to Agentic RAG; "
                    f"prohibited portion ({', '.join(prohibited_reasons)}) refused."
                ),
            )
        return OrchestratorDecision(
            intent=prohibited_reasons[0],
            scope="prohibited",
            scheme_names=schemes,
            sub_queries=(),
            prohibited_reasons=tuple(prohibited_reasons),
            routing_note=(
                f"Prohibited scope ({', '.join(prohibited_reasons)}): "
                "routed to SEBI/AMFI polite refusal path."
            ),
        )

    if _UNSUPPORTED_AMC_RE.search(question) and not schemes:
        return OrchestratorDecision(
            intent="out_of_scope",
            scope="out_of_scope",
            scheme_names=(),
            sub_queries=(question,),
            prohibited_reasons=(),
            routing_note="Unsupported AMC query routed to Agentic RAG for searched-docs fallback.",
        )

    if factual_intents:
        return OrchestratorDecision(
            intent=factual_intents[0],
            scope="factual",
            scheme_names=schemes,
            sub_queries=_build_sub_queries(question, factual_intents, schemes),
            prohibited_reasons=(),
            routing_note=f"Factual query ({', '.join(factual_intents)}) routed to Agentic RAG.",
        )

    return OrchestratorDecision(
        intent="general_query",
        scope="out_of_scope",
        scheme_names=schemes,
        sub_queries=(question,),
        prohibited_reasons=(),
        routing_note="Unclassified query routed to Agentic RAG for corpus coverage verification.",
    )
