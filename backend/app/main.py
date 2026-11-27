from __future__ import annotations

import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

_PROJECT_ROOT = str(Path(__file__).resolve().parents[2])
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from app.api.approvals import router as approvals_router  # noqa: E402
from app.api.drafts import router as drafts_router  # noqa: E402
from app.api.explainers import router as explainers_router  # noqa: E402
from app.api.health import router as health_router  # noqa: E402
from app.api.questions import router as questions_router  # noqa: E402
from app.api.reviews import router as reviews_router  # noqa: E402
from app.api.sources import router as sources_router  # noqa: E402
from app.api.state import router as state_router  # noqa: E402
from app.api.workflows import router as workflows_router  # noqa: E402
from app.config import get_settings, load_allowlist_config  # noqa: E402
from app.guardrails.middleware import PiiIngressMiddleware  # noqa: E402
from app.logging_config import configure_logging  # noqa: E402
from app.scheduler.jobs import WeeklyPulseScheduler  # noqa: E402

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize logging, verify allowlist, and optionally run weekly scheduler."""
    settings = get_settings()
    configure_logging(settings.LOG_LEVEL)
    allowlist = load_allowlist_config(settings)
    logger.info(
        "NexusIQ backend initialized (env=%s, hdfc_schemes=%d)",
        settings.APP_ENV,
        len(allowlist.get("official_sources", {}).get("hdfc_schemes", [])),
    )
    scheduler: WeeklyPulseScheduler | None = None
    if settings.ENABLE_SCHEDULER:
        scheduler = WeeklyPulseScheduler(settings=settings)
        await scheduler.start()
    try:
        yield
    finally:
        if scheduler is not None:
            await scheduler.stop()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()
    application = FastAPI(
        title=settings.APP_NAME,
        version="0.1.0",
        description="Multi-Agent Agentic RAG System for Customer Support and Product Intelligence",
        lifespan=lifespan,
    )
    application.add_middleware(PiiIngressMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.include_router(health_router)
    application.include_router(sources_router)
    application.include_router(reviews_router)
    application.include_router(questions_router)
    application.include_router(drafts_router)
    application.include_router(workflows_router)
    application.include_router(approvals_router)
    application.include_router(explainers_router)
    application.include_router(state_router)
    return application


app = create_app()
