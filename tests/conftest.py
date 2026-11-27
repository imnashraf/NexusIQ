from __future__ import annotations

from collections.abc import Generator

import pytest

from app.config import get_settings


@pytest.fixture(autouse=True)
def _isolate_unit_tests_from_live_llm_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[None, None, None]:
    """Keep offline unit tests deterministic even when .env defines live LLM keys."""
    for key in ("GROQ_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(key, "")
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()
