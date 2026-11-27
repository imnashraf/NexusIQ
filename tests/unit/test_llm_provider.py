from __future__ import annotations

import sys
from types import SimpleNamespace

from app.agents.llm_client import (
    DEFAULT_ANTHROPIC_MODEL,
    DEFAULT_GROQ_MODEL,
    DEFAULT_OPENAI_MODEL,
    GroundedSupportSynthesizer,
    has_llm_credentials,
    parse_llm_json_object,
    resolve_llm_model,
)
from app.config import Settings


def test_groq_provider_selection_and_synthesis(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class _FakeCompletions:
        def create(self, **kwargs: object) -> object:
            captured.update(kwargs)
            url = "https://www.hdfcfund.com/explore/mutual-funds/hdfc-flexi-cap-fund"
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=(
                                f"HDFC Flexi Cap Fund Direct Plan charges 0.78% TER. "
                                f"Official source: {url}"
                            )
                        )
                    )
                ]
            )

    class _FakeOpenAI:
        def __init__(self, *, api_key: str, base_url: str | None = None, timeout: float) -> None:
            captured["api_key"] = api_key
            captured["base_url"] = base_url
            captured["timeout"] = timeout
            self.chat = SimpleNamespace(completions=_FakeCompletions())

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=_FakeOpenAI))

    settings = Settings(
        LLM_PROVIDER="groq",
        LLM_MODEL="gpt-4o-mini",
        GROQ_API_KEY="gsk_test_groq_key",
    )
    assert has_llm_credentials(settings) is True
    assert resolve_llm_model(settings) == DEFAULT_GROQ_MODEL

    draft = GroundedSupportSynthesizer(settings=settings).synthesize(
        question="What is the TER of HDFC Flexi Cap Fund Direct Plan?",
        evidence_snippets=["Direct Plan Total Expense Ratio is 0.78%."],
        citation_url="https://www.hdfcfund.com/explore/mutual-funds/hdfc-flexi-cap-fund",
        max_sentences=3,
    )
    assert "0.78%" in draft
    assert captured["api_key"] == "gsk_test_groq_key"
    assert captured["base_url"] == "https://api.groq.com/openai/v1"
    assert captured["model"] == "openai/gpt-oss-120b"


def test_anthropic_provider_selection_and_synthesis(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class _FakeMessages:
        def create(self, **kwargs: object) -> object:
            captured.update(kwargs)
            return SimpleNamespace(
                content=[
                    SimpleNamespace(
                        type="text",
                        text=(
                            "HDFC Flexi Cap Fund Direct Plan charges a 0.78% TER. "
                            "Official source: "
                            "https://www.hdfcfund.com/explore/mutual-funds/hdfc-flexi-cap-fund"
                        ),
                    )
                ]
            )

    class _FakeAnthropic:
        def __init__(self, *, api_key: str, timeout: float) -> None:
            captured["api_key"] = api_key
            captured["timeout"] = timeout
            self.messages = _FakeMessages()

    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=_FakeAnthropic))

    settings = Settings(
        LLM_PROVIDER="anthropic",
        LLM_MODEL="gpt-4o-mini",
        ANTHROPIC_API_KEY="sk-ant-test-key",
        OPENAI_API_KEY="",
    )
    assert has_llm_credentials(settings) is True
    assert resolve_llm_model(settings) == DEFAULT_ANTHROPIC_MODEL

    synthesizer = GroundedSupportSynthesizer(settings=settings)
    draft = synthesizer.synthesize(
        question="What is the TER of HDFC Flexi Cap Fund Direct Plan?",
        evidence_snippets=["Direct Plan Total Expense Ratio is 0.78%."],
        citation_url="https://www.hdfcfund.com/explore/mutual-funds/hdfc-flexi-cap-fund",
        max_sentences=3,
    )

    assert "0.78%" in draft
    assert captured["api_key"] == "sk-ant-test-key"
    assert captured["model"] == DEFAULT_ANTHROPIC_MODEL


def test_openai_provider_and_deterministic_fallback(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class _FakeCompletions:
        def create(self, **kwargs: object) -> object:
            captured.update(kwargs)
            url = "https://www.amfiindia.com/investor-corner/knowledge-center/elss.html"
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=(
                                f"ELSS funds carry a 3-year lock-in period. Official source: {url}"
                            )
                        )
                    )
                ]
            )

    class _FakeOpenAI:
        def __init__(self, *, api_key: str, timeout: float) -> None:
            captured["api_key"] = api_key
            self.chat = SimpleNamespace(completions=_FakeCompletions())

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=_FakeOpenAI))

    openai_settings = Settings(
        LLM_PROVIDER="openai",
        LLM_MODEL="claude-sonnet-4-6",
        OPENAI_API_KEY="sk-openai-test",
    )
    assert resolve_llm_model(openai_settings) == DEFAULT_OPENAI_MODEL

    draft = GroundedSupportSynthesizer(settings=openai_settings).synthesize(
        question="What is the lock-in period for ELSS?",
        evidence_snippets=["ELSS has a statutory 3-year lock-in period."],
        citation_url="https://www.amfiindia.com/investor-corner/knowledge-center/elss.html",
    )
    assert "3-year lock-in" in draft
    assert captured["model"] == DEFAULT_OPENAI_MODEL

    no_key_settings = Settings(
        LLM_PROVIDER="anthropic",
        LLM_MODEL="claude-sonnet-4-6",
        ANTHROPIC_API_KEY="",
    )
    assert has_llm_credentials(no_key_settings) is False
    fallback = GroundedSupportSynthesizer(settings=no_key_settings).synthesize(
        question="What is the exit load?",
        evidence_snippets=["Exit load is 1% if redeemed within 1 year."],
        citation_url="https://www.hdfcfund.com/explore/mutual-funds/hdfc-flexi-cap-fund",
    )
    assert "https://www.hdfcfund.com/explore/mutual-funds/hdfc-flexi-cap-fund" in fallback


def test_parse_llm_json_object_strips_markdown_fences() -> None:
    raw = '```json\n{"bullets": ["Direct plan TER is lower than Regular plan."]}\n```'
    parsed = parse_llm_json_object(raw)
    assert parsed == {"bullets": ["Direct plan TER is lower than Regular plan."]}


def test_extract_urls_strips_enclosing_cjk_and_square_brackets() -> None:
    from app.guardrails.validators import extract_urls

    url = "https://www.hdfcfund.com/explore/mutual-funds/hdfc-mid-cap-opportunities-fund"
    assert extract_urls(f"TER is 0.76%【{url}】.") == [url]
    assert extract_urls(f"See [{url}].") == [url]


def test_normalize_llm_text_replaces_narrow_spaces_and_nb_hyphens() -> None:
    from app.agents.llm_client import _normalize_llm_text

    assert _normalize_llm_text("mutual\u2011fund KYC fee is Rs.\u202f0.") == (
        "mutual-fund KYC fee is Rs. 0."
    )
