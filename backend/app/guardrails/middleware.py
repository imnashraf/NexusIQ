from __future__ import annotations

import json
import re
from typing import Any

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.guardrails.pii import scan_and_redact_pii

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


def _scan_json_value(value: Any, found_types: set[str], *, key_name: str | None = None) -> Any:
    """Recursively scan and redact PII inside decoded JSON payloads."""
    if isinstance(value, str):
        if key_name == "content_hash" and _SHA256_HEX_RE.fullmatch(value.strip()):
            return value
        if key_name and key_name.endswith("_id") and _UUID_RE.fullmatch(value.strip()):
            return value
        result = scan_and_redact_pii(value)
        if result.has_pii:
            found_types.update(match.entity_type for match in result.entities)
            return result.redacted_text
        return value
    if isinstance(value, list):
        return [_scan_json_value(item, found_types) for item in value]
    if isinstance(value, dict):
        return {k: _scan_json_value(v, found_types, key_name=str(k)) for k, v in value.items()}
    return value


class PiiIngressMiddleware:
    """Pure ASGI middleware to refuse or redact sensitive PII on JSON write requests."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        reject_paths: tuple[str, ...] = ("/api/questions",),
    ) -> None:
        self.app = app
        self.reject_paths = reject_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "GET")
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        content_type = headers.get(b"content-type", b"").decode("latin-1")

        if method not in {"POST", "PUT", "PATCH"} or "application/json" not in content_type:
            await self.app(scope, receive, send)
            return

        body_chunks: list[bytes] = []
        while True:
            message = await receive()
            body_chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                break
        raw_body = b"".join(body_chunks)

        if not raw_body:
            await self.app(scope, receive, send)
            return

        try:
            decoded = json.loads(raw_body)
        except json.JSONDecodeError:
            await self._forward_body(scope, raw_body, send)
            return

        detected_types: set[str] = set()
        sanitized = _scan_json_value(decoded, detected_types)
        scope.setdefault("state", {})
        scope["state"]["pii_detected"] = bool(detected_types)
        scope["state"]["pii_entity_types"] = sorted(detected_types)

        path = scope.get("path", "")
        if detected_types and any(path.startswith(p) for p in self.reject_paths):
            response = JSONResponse(
                status_code=422,
                content={
                    "status": "refused_pii",
                    "pii_detected": True,
                    "entity_types": sorted(detected_types),
                    "detail": (
                        "Submission rejected: sensitive personal information "
                        "(PAN, Aadhaar, account number, OTP, or phone) is not permitted "
                        "and was neither logged nor stored."
                    ),
                },
            )
            await response(scope, receive, send)
            return

        forward_bytes = json.dumps(sanitized).encode("utf-8") if detected_types else raw_body
        await self._forward_body(scope, forward_bytes, send)

    async def _forward_body(self, scope: Scope, body: bytes, send: Send) -> None:
        sent = False

        async def _replay_receive() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        await self.app(scope, _replay_receive, send)
