from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from app.guardrails.pii import redact_pii


def scrub_log_text(message: str) -> str:
    """Redact sensitive PII patterns from log strings using the central PII guard."""
    return redact_pii(message)


class PiiRedactingFilter(logging.Filter):
    """Logging filter that strips sensitive PII tokens from all log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = scrub_log_text(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: scrub_log_text(str(v)) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    scrub_log_text(arg) if isinstance(arg, str) else arg for arg in record.args
                )
        return True


class JsonLogFormatter(logging.Formatter):
    """Minimal structured JSON formatter for consistent observability."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": scrub_log_text(record.getMessage()),
        }
        if record.exc_info:
            payload["exception"] = scrub_log_text(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=True)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logging with JSON formatting and mandatory PII redaction."""
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())
    handler.addFilter(PiiRedactingFilter())

    root.handlers.clear()
    root.addHandler(handler)
