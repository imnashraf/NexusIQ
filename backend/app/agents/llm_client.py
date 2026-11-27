from __future__ import annotations

import json
import logging
import re
from typing import Any, Protocol

from app.config import Settings, get_settings
from app.guardrails.validators import count_sentences

logger = logging.getLogger(__name__)

DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-6"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"


def normalized_llm_provider(settings: Settings) -> str:
    """Return canonical lowercase LLM provider identifier."""
    provider = settings.LLM_PROVIDER.strip().lower()
    if provider in {"claude", "anthropic"}:
        return "anthropic"
    if provider == "groq":
        return "groq"
    return provider or "groq"


def has_llm_credentials(settings: Settings) -> bool:
    """Return True when the configured LLM provider has a non-empty API key."""
    provider = normalized_llm_provider(settings)
    if provider == "groq":
        return bool(settings.GROQ_API_KEY.strip() or settings.OPENAI_API_KEY.strip())
    if provider == "anthropic":
        return bool(settings.ANTHROPIC_API_KEY.strip())
    if provider == "openai":
        return bool(settings.OPENAI_API_KEY.strip())
    return False


def resolve_llm_model(settings: Settings) -> str:
    """Resolve the model name for the configured provider with safe cross-provider defaults."""
    provider = normalized_llm_provider(settings)
    model = settings.LLM_MODEL.strip()
    if provider == "groq":
        if not model or model.startswith(("gpt-", "claude-")):
            return DEFAULT_GROQ_MODEL
        return model
    if provider == "anthropic":
        if not model or not model.startswith("claude-"):
            return DEFAULT_ANTHROPIC_MODEL
        return model
    if not model or not model.startswith(("gpt-", "o1", "o3", "o4")):
        return DEFAULT_OPENAI_MODEL
    return model


def _normalize_llm_text(text: str) -> str:
    """Normalize typographic non-breaking spaces/hyphens returned by reasoning models."""
    return text.replace("\u202f", " ").replace("\u00a0", " ").replace("\u2011", "-").strip()


def parse_llm_json_object(raw: str) -> dict[str, Any] | None:
    """Parse a JSON object returned by an LLM, stripping optional markdown fences."""
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def call_chat_completion(
    *,
    settings: Settings,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int = 800,
    json_mode: bool = False,
) -> str | None:
    """Invoke the configured LLM provider (Groq, Anthropic Claude, or OpenAI) with fallback."""
    if not has_llm_credentials(settings):
        return None

    provider = normalized_llm_provider(settings)
    model = resolve_llm_model(settings)

    try:
        if provider == "anthropic":
            from anthropic import Anthropic

            system_text = (
                f"{system_prompt} Respond ONLY with a valid JSON object "
                "and no markdown code fences."
                if json_mode
                else system_prompt
            )
            client = Anthropic(api_key=settings.ANTHROPIC_API_KEY.strip(), timeout=15.0)
            message = client.messages.create(
                model=model,
                max_tokens=max_tokens,
                temperature=0.0,
                system=system_text,
                messages=[{"role": "user", "content": user_prompt}],
            )
            parts = [
                getattr(block, "text", "")
                for block in getattr(message, "content", [])
                if getattr(block, "type", None) == "text"
            ]
            text = _normalize_llm_text("\n".join(part for part in parts if part))
            return text or None

        if provider in {"groq", "openai"}:
            from openai import OpenAI

            if provider == "groq":
                api_key = settings.GROQ_API_KEY.strip() or settings.OPENAI_API_KEY.strip()
                client = OpenAI(
                    api_key=api_key,
                    base_url=settings.GROQ_BASE_URL.strip() or "https://api.groq.com/openai/v1",
                    timeout=15.0,
                )
            else:
                client = OpenAI(api_key=settings.OPENAI_API_KEY.strip(), timeout=15.0)

            kwargs: dict[str, Any] = {
                "model": model,
                "temperature": 0.0,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            if json_mode:
                kwargs["response_format"] = {"type": "json_object"}
            completion = client.chat.completions.create(**kwargs)
            text = _normalize_llm_text(completion.choices[0].message.content or "")
            return text or None

        logger.warning("Unsupported LLM_PROVIDER '%s'; falling back to deterministic.", provider)
        return None
    except Exception as exc:
        logger.warning(
            "LLM synthesis (%s) failed (%s); falling back to deterministic.",
            provider,
            type(exc).__name__,
        )
        return None


class SupportSynthesizer(Protocol):
    """Protocol for synthesizing concise, grounded <=3-sentence support drafts."""

    def synthesize(
        self,
        *,
        question: str,
        evidence_snippets: list[str],
        citation_url: str,
        max_sentences: int = 3,
    ) -> str: ...


def _split_candidate_sentences(text: str) -> list[str]:
    protected = re.sub(r"(?<=\d)\.(?=\d)", "__DOT__", text.strip())
    protected = re.sub(r"\bRs\.", "Rs__DOT__", protected, flags=re.IGNORECASE)
    raw_parts = [p.strip() for p in re.split(r"[.!?]+(?:\s+|$)", protected) if p.strip()]
    restored = [p.replace("__DOT__", ".").replace("Rs__DOT__", "Rs.") for p in raw_parts]
    return [f"{part}." if not part.endswith((".", "!", "?")) else part for part in restored]


class GroundedSupportSynthesizer:
    """Synthesizes <=3-sentence grounded drafts via Claude, OpenAI, or deterministic fallback."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def synthesize(
        self,
        *,
        question: str,
        evidence_snippets: list[str],
        citation_url: str,
        max_sentences: int = 3,
    ) -> str:
        if has_llm_credentials(self.settings):
            llm_draft = self._try_llm(
                question=question,
                evidence_snippets=evidence_snippets,
                citation_url=citation_url,
                max_sentences=max_sentences,
            )
            if llm_draft:
                return llm_draft

        return self._deterministic_synthesis(
            question=question,
            evidence_snippets=evidence_snippets,
            citation_url=citation_url,
            max_sentences=max_sentences,
        )

    def _try_llm(
        self,
        *,
        question: str,
        evidence_snippets: list[str],
        citation_url: str,
        max_sentences: int,
    ) -> str | None:
        context_block = "\n".join(f"- {snippet}" for snippet in evidence_snippets[:4])
        return call_chat_completion(
            settings=self.settings,
            system_prompt=(
                "You are a factual mutual fund support assistant for Groww. "
                f"Answer using ONLY the provided verified evidence in at most "
                f"{max_sentences} sentences. Never give investment advice or predict "
                "returns. Include the exact plain citation URL once without surrounding "
                "brackets or parentheses."
            ),
            user_prompt=(
                f"Question: {question}\n\n"
                f"Verified Evidence:\n{context_block}\n\n"
                f"Citation URL: {citation_url}"
            ),
            max_tokens=400,
        )

    def _deterministic_synthesis(
        self,
        *,
        question: str,
        evidence_snippets: list[str],
        citation_url: str,
        max_sentences: int,
    ) -> str:
        query_terms = set(re.findall(r"[a-z0-9]{3,}", question.lower()))
        candidate_sentences: list[tuple[int, str]] = []
        seen: set[str] = set()

        for snippet in evidence_snippets:
            for sentence in _split_candidate_sentences(snippet):
                normalized = sentence.lower()
                if normalized in seen or len(sentence) < 12:
                    continue
                seen.add(normalized)
                sent_terms = set(re.findall(r"[a-z0-9]{3,}", normalized))
                overlap = len(query_terms & sent_terms)
                candidate_sentences.append((overlap, sentence))

        candidate_sentences.sort(key=lambda item: item[0], reverse=True)
        chosen = [s for _, s in candidate_sentences[: max(1, max_sentences - 1)]]
        if not chosen:
            chosen = ["Official scheme documentation provides the verified details for your query."]

        citation_sentence = f"Official source: {citation_url}"
        draft = " ".join(chosen + [citation_sentence])
        while count_sentences(draft) > max_sentences and len(chosen) > 1:
            chosen.pop()
            draft = " ".join(chosen + [citation_sentence])
        return draft
