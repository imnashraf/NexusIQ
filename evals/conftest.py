from __future__ import annotations

import json
import logging
import os
from collections.abc import Generator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db.base import Base
from app.db.session import get_db, get_engine, get_session_factory
from app.main import app
from app.mcp_gateway.client import HttpMcpGateway, McpGatewayProtocol, get_mcp_gateway
from evals.harness import (
    EvalRuntime,
    MemoryLogCaptureHandler,
    seed_verified_official_corpus,
)


@pytest.fixture()
def eval_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[EvalRuntime, None, None]:
    """Provide an integrated E2E runtime (live NEXUSIQ_BASE_URL or in-process app)."""
    base_url = os.environ.get("NEXUSIQ_BASE_URL", "").strip()
    if base_url:
        with httpx.Client(base_url=base_url, timeout=30.0) as client:
            yield EvalRuntime(client=client, is_remote=True)
        return

    for key in ("GROQ_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(key, "")
    get_settings.cache_clear()

    db_file = tmp_path / "nexusiq_eval.db"
    db_url = f"sqlite:///{db_file}"
    engine = get_engine(db_url)
    Base.metadata.create_all(bind=engine)
    session_factory = get_session_factory(db_url)

    with session_factory() as seed_db:
        seed_verified_official_corpus(seed_db)

    mcp_calls: list[dict[str, Any]] = []

    def _mcp_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        tool_name = body["params"]["name"]
        mcp_calls.append({"url": str(request.url), "tool": tool_name, "body": body})
        return httpx.Response(
            200,
            json={"jsonrpc": "2.0", "id": body["id"], "result": {"id": f"eval-{len(mcp_calls)}"}},
        )

    mock_http_client = httpx.Client(transport=httpx.MockTransport(_mcp_handler))
    test_settings = Settings(
        DATABASE_URL=db_url,
        GROQ_API_KEY="",
        ANTHROPIC_API_KEY="",
        OPENAI_API_KEY="",
        GOOGLE_DOC_TARGET_ID="eval-gdoc-target",
        GMAIL_DRAFT_RECIPIENT="eval-growth@groww.in",
        MCP_DRY_RUN=False,
    )

    def _override_db() -> Generator[Session, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    def _override_mcp() -> McpGatewayProtocol:
        return HttpMcpGateway(settings=test_settings, client=mock_http_client)

    log_handler = MemoryLogCaptureHandler()
    root_logger = logging.getLogger()
    root_logger.addHandler(log_handler)

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_mcp_gateway] = _override_mcp
    try:
        yield EvalRuntime(
            client=TestClient(app),
            is_remote=False,
            session_factory=session_factory,
            mcp_calls=mcp_calls,
            log_handler=log_handler,
        )
    finally:
        app.dependency_overrides.clear()
        root_logger.removeHandler(log_handler)
        mock_http_client.close()
