from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

import yaml
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Typed application settings loaded from environment and .env files."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "NexusIQ"
    APP_ENV: str = "development"
    LOG_LEVEL: str = "INFO"
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000

    SUPABASE_URL: str = ""
    SUPABASE_SERVICE_ROLE_KEY: str = ""
    DATABASE_URL: str = (
        "postgresql+psycopg://postgres:change_me@localhost:5432/postgres?sslmode=require"
    )
    ALLOWLIST_CONFIG_PATH: str = "config/allowlist.yaml"

    # Non-negotiable structural constraints
    MAX_DRAFT_SENTENCES: int = Field(default=3, ge=1, le=3)
    DRAFT_CITATION_COUNT: int = Field(default=1, ge=1, le=1)
    MAX_PULSE_WORDS: int = Field(default=250, ge=1, le=250)
    MAX_EXPLAINER_BULLETS: int = Field(default=6, ge=1, le=6)
    EXPLAINER_LINK_COUNT: int = Field(default=2, ge=2, le=2)
    RECURRING_QUERY_THRESHOLD: int = Field(default=5, ge=1)
    RECURRING_WINDOW_DAYS: int = Field(default=7, ge=1)

    # LLM & Embeddings
    LLM_PROVIDER: str = "groq"
    LLM_MODEL: str = "openai/gpt-oss-120b"
    EMBEDDING_MODEL: str = "text-embedding-3-small"
    GROQ_API_KEY: str = ""
    GROQ_BASE_URL: str = "https://api.groq.com/openai/v1"
    ANTHROPIC_API_KEY: str = ""
    OPENAI_API_KEY: str = ""

    # Approval-Gated MCP Endpoints
    GOOGLE_DOCS_MCP_URL: str = "http://localhost:8101/mcp"
    GMAIL_MCP_URL: str = "http://localhost:8102/mcp"
    GOOGLE_DOC_TARGET_ID: str = ""
    GMAIL_DRAFT_RECIPIENT: str = ""
    MCP_DRY_RUN: bool = False

    # Scheduler
    ENABLE_SCHEDULER: bool = False
    WEEKLY_PULSE_INTERVAL_HOURS: int = Field(default=168, ge=1)

    # CORS
    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: Any) -> list[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return ["http://localhost:3000"]
            if text.startswith("["):
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            return [part.strip() for part in text.split(",") if part.strip()]
        return ["http://localhost:3000"]

    @property
    def allowlist_path(self) -> Path:
        """Return absolute path to the official source allowlist YAML."""
        candidate = Path(self.ALLOWLIST_CONFIG_PATH)
        return candidate if candidate.is_absolute() else PROJECT_ROOT / candidate


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()


def load_allowlist_config(settings: Settings | None = None) -> dict[str, Any]:
    """Load the official source allowlist and milestone audit registry."""
    active_settings = settings or get_settings()
    path = active_settings.allowlist_path
    if not path.exists():
        raise FileNotFoundError(f"Allowlist config not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError("Allowlist config must deserialize to a mapping.")
    return data
