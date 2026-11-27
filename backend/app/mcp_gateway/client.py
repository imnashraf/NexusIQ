from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import uuid4

import httpx

from app.config import Settings, get_settings
from app.logging_config import scrub_log_text

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class McpExecutionResult:
    """Normalized outcome of an approval-gated MCP tool invocation."""

    ok: bool
    provider: str
    tool_name: str
    external_id: str | None = None
    error: str | None = None
    response_meta: dict[str, Any] = field(default_factory=dict)


class McpGatewayProtocol(Protocol):
    """Protocol for single-action MCP external integrations (Google Docs & Gmail draft-only)."""

    def append_google_doc(self, target_ref: str, payload: dict[str, Any]) -> McpExecutionResult: ...

    def create_gmail_draft(
        self, target_ref: str, payload: dict[str, Any]
    ) -> McpExecutionResult: ...


class HttpMcpGateway:
    """JSON-RPC HTTP client invoking Google Docs append and Gmail draft-only MCP tools."""

    def __init__(
        self,
        settings: Settings | None = None,
        client: httpx.Client | None = None,
        *,
        timeout_seconds: float = 15.0,
    ) -> None:
        self.settings = settings or get_settings()
        self._client = client
        self._timeout_seconds = timeout_seconds

    def append_google_doc(self, target_ref: str, payload: dict[str, Any]) -> McpExecutionResult:
        """Append approved pulse/explainer content to the configured Google Doc."""
        if self.settings.MCP_DRY_RUN:
            return McpExecutionResult(
                ok=True,
                provider="google_docs",
                tool_name="google_docs.append",
                external_id=f"dryrun-gdoc-{uuid4().hex[:10]}",
                response_meta={"mode": "dry_run", "target_ref": target_ref},
            )

        arguments = {
            "document_id": target_ref,
            "title": payload.get("title", "NexusIQ Weekly Product Pulse"),
            "content": payload.get("markdown_body", ""),
        }
        return self._invoke_mcp_tool(
            endpoint=self.settings.GOOGLE_DOCS_MCP_URL,
            provider="google_docs",
            tool_name="google_docs.append",
            arguments=arguments,
        )

    def create_gmail_draft(self, target_ref: str, payload: dict[str, Any]) -> McpExecutionResult:
        """Create a Gmail draft only (never auto-sends) for the approved pulse/explainer."""
        if self.settings.MCP_DRY_RUN:
            return McpExecutionResult(
                ok=True,
                provider="gmail",
                tool_name="gmail.create_draft",
                external_id=f"dryrun-draft-{uuid4().hex[:10]}",
                response_meta={"mode": "dry_run", "to": target_ref, "draft_only": True},
            )

        arguments = {
            "to": target_ref,
            "subject": payload.get("subject", "NexusIQ Weekly Product Pulse"),
            "body": payload.get("body_text", ""),
            "send": False,
        }
        return self._invoke_mcp_tool(
            endpoint=self.settings.GMAIL_MCP_URL,
            provider="gmail",
            tool_name="gmail.create_draft",
            arguments=arguments,
        )

    def _invoke_mcp_tool(
        self,
        *,
        endpoint: str,
        provider: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> McpExecutionResult:
        rpc_payload = {
            "jsonrpc": "2.0",
            "id": str(uuid4()),
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
        owns_client = self._client is None
        active_client = self._client or httpx.Client(timeout=self._timeout_seconds)
        try:
            response = active_client.post(endpoint, json=rpc_payload)
            if response.status_code >= 400:
                return McpExecutionResult(
                    ok=False,
                    provider=provider,
                    tool_name=tool_name,
                    error=scrub_log_text(f"MCP HTTP {response.status_code}"),
                )
            data = response.json() if response.content else {}
            if isinstance(data, dict) and data.get("error"):
                err_obj = data["error"]
                err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                return McpExecutionResult(
                    ok=False,
                    provider=provider,
                    tool_name=tool_name,
                    error=scrub_log_text(f"MCP error: {err_msg}"),
                )
            result_obj = data.get("result", data) if isinstance(data, dict) else {}
            ext_id = None
            if isinstance(result_obj, dict):
                raw_id = (
                    result_obj.get("document_id")
                    or result_obj.get("draft_id")
                    or result_obj.get("id")
                )
                ext_id = str(raw_id) if raw_id else None
            return McpExecutionResult(
                ok=True,
                provider=provider,
                tool_name=tool_name,
                external_id=ext_id,
                response_meta=result_obj if isinstance(result_obj, dict) else {},
            )
        except Exception as exc:
            sanitized = scrub_log_text(f"{type(exc).__name__}: {exc}")
            logger.warning("MCP invocation failed for %s (%s)", tool_name, sanitized)
            return McpExecutionResult(
                ok=False,
                provider=provider,
                tool_name=tool_name,
                error=sanitized,
            )
        finally:
            if owns_client:
                active_client.close()


def get_mcp_gateway() -> McpGatewayProtocol:
    """FastAPI dependency returning the configured approval-gated MCP gateway."""
    return HttpMcpGateway(get_settings())
