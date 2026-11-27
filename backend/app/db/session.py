from __future__ import annotations

from collections.abc import Generator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings


def _normalize_database_url(url: str) -> str:
    """Ensure postgresql URLs default to the psycopg v3 driver."""
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


@lru_cache
def get_engine(database_url: str | None = None) -> Engine:
    """Build and cache the SQLAlchemy Engine for Supabase Postgres or SQLite tests."""
    url = _normalize_database_url(database_url or get_settings().DATABASE_URL)
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, pool_pre_ping=True, connect_args=connect_args)


def get_session_factory(database_url: str | None = None) -> sessionmaker[Session]:
    """Return a configured sessionmaker bound to the active engine."""
    return sessionmaker(
        bind=get_engine(database_url),
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding an isolated database session."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()
