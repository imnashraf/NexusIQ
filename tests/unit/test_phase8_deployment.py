from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import SourceRegistry
from app.db.session import get_db, get_engine, get_session_factory
from app.main import app
from ingestion.common import upsert_source_chunks


@pytest.fixture()
def freshness_client(tmp_path: Path) -> Generator[tuple[TestClient, Session], None, None]:
    db_file = tmp_path / "phase8_test.db"
    db_url = f"sqlite:///{db_file}"
    engine = get_engine(db_url)
    Base.metadata.create_all(bind=engine)
    session_factory = get_session_factory(db_url)

    def _override_db() -> Generator[Session, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    try:
        with session_factory() as db:
            yield TestClient(app), db
    finally:
        app.dependency_overrides.clear()


def test_freshness_monitor_reports_ok_and_degraded_states(
    freshness_client: tuple[TestClient, Session],
) -> None:
    client, db = freshness_client
    upsert_source_chunks(
        db,
        url="https://www.hdfcfund.com/explore/mutual-funds/hdfc-flexi-cap-fund",
        publisher="AMC",
        scheme_name="HDFC Flexi Cap Fund",
        doc_type="scheme_page",
        text="HDFC Flexi Cap Fund Direct Plan expense ratio is 0.78%.",
        claims=["Direct Plan TER: 0.78%"],
    )
    db.commit()

    ok_resp = client.get("/api/health/freshness")
    assert ok_resp.status_code == 200
    ok_data = ok_resp.json()
    assert ok_data["status"] == "ok"
    assert ok_data["database_ok"] is True
    assert ok_data["source_freshness"]["ok"] == 1
    assert ok_data["source_freshness"]["stale_over_7d"] == 0

    # Mark source stale (>7 days old) -> status becomes degraded
    src = db.query(SourceRegistry).first()
    assert src is not None
    src.last_checked_at = datetime.now(UTC) - timedelta(days=9)
    db.commit()

    degraded_resp = client.get("/api/health/freshness")
    assert degraded_resp.status_code == 200
    degraded_data = degraded_resp.json()
    assert degraded_data["status"] == "degraded"
    assert degraded_data["source_freshness"]["stale_over_7d"] == 1


def test_managed_infra_artifacts_exist_without_docker_dependencies() -> None:
    root = Path(__file__).resolve().parents[2]
    expected_files = (
        root / "infra" / "postgres" / "init.sql",
        root / "infra" / "render" / "render.yaml",
        root / "infra" / "vercel" / "vercel.json",
        root / "infra" / "railway" / "Procfile",
        root / "infra" / "railway" / "railway.toml",
        root / "infra" / "scripts" / "deploy_prepare.sh",
        root / "infra" / "scripts" / "post_deploy_smoke.py",
        root / "infra" / "DEPLOYMENT.md",
    )
    for path in expected_files:
        assert path.exists(), f"Missing deployment artifact: {path}"
        content = path.read_text(encoding="utf-8")
        assert "FROM " not in content and "docker-compose" not in content

    readme = root / "README.md"
    assert readme.exists()
    health_resp = TestClient(app).get("/api/health")
    assert health_resp.status_code == 200
    summary = health_resp.json()["allowlist_summary"]
    assert summary["hdfc_schemes_count"] == 5
    assert summary["total_official_urls_count"] == 32


def test_vercel_entrypoint_and_flexible_cors_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    from api.index import app as vercel_app
    from app.config import Settings

    monkeypatch.setenv(
        "CORS_ORIGINS", "https://frontend-xi-three-87.vercel.app,http://localhost:3000"
    )
    parsed_settings = Settings()
    assert parsed_settings.CORS_ORIGINS == [
        "https://frontend-xi-three-87.vercel.app",
        "http://localhost:3000",
    ]

    resp = TestClient(vercel_app).get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
