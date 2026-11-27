from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import OfficialCorpusChunk, PlayStoreReview, SourceRegistry
from app.db.session import get_db, get_engine, get_session_factory
from app.guardrails.validators import SourceAllowlistValidator
from app.main import app
from ingestion.amfi_sebi_ingestor import parse_amfi_nav_text
from ingestion.common import fetch_allowlisted_url, upsert_source_chunks
from ingestion.corpus_runner import refresh_official_corpus
from ingestion.playstore_ingestor import ingest_reviews_csv

_AMFI_SAMPLE = "\n".join(
    [
        (
            "Scheme Code;ISIN Div Payout/ ISIN Growth;"
            "ISIN Div Reinvestment;Scheme Name;Net Asset Value;Date"
        ),
        "Open Ended Schemes(Equity Scheme - Mid Cap Fund)",
        (
            "118989;INF179K01XQ0;-;"
            "HDFC Mid-Cap Opportunities Fund - Direct Plan - Growth Option;198.4200;20-Nov-2026"
        ),
        (
            "105758;INF179K01CR2;-;"
            "HDFC Mid-Cap Opportunities Fund - Regular Plan - Growth Option;176.1100;20-Nov-2026"
        ),
        "120503;INF846K01DP8;-;Axis Small Cap Fund - Direct Plan - Growth;92.1000;20-Nov-2026",
    ]
)


@pytest.fixture()
def isolated_db_session(tmp_path: Path) -> Generator[tuple[str, Session], None, None]:
    db_file = tmp_path / "phase2_test.db"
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
        with session_factory() as session:
            yield db_url, session
    finally:
        app.dependency_overrides.clear()


def test_parse_amfi_nav_filters_hdfc_and_tags_plan_type() -> None:
    records = parse_amfi_nav_text(_AMFI_SAMPLE, scheme_keywords=("hdfc",))
    assert len(records) == 2
    assert records[0].scheme_code == "118989"
    assert records[0].plan_type == "Direct"
    assert records[1].plan_type == "Regular"


def test_fetch_rejects_off_allowlist_redirect() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.hdfcfund.com":
            return httpx.Response(
                302,
                headers={"Location": "https://www.moneycontrol.com/mutual-funds/hijack"},
            )
        return httpx.Response(200, text="Third party blog content")

    client = httpx.Client(transport=httpx.MockTransport(_handler), follow_redirects=True)
    outcome = fetch_allowlisted_url(
        "https://www.hdfcfund.com/scheme-redirect",
        SourceAllowlistValidator(),
        client=client,
    )
    assert outcome.ok is False
    assert "outside official allowlist" in outcome.error


def test_refresh_failure_preserves_existing_corpus_chunks(
    isolated_db_session: tuple[str, Session],
) -> None:
    _, session = isolated_db_session
    url = "https://www.hdfcfund.com/hdfc-mid-cap"
    upsert_source_chunks(
        session,
        url=url,
        publisher="AMC",
        scheme_name="HDFC Mid-Cap Opportunities Fund",
        doc_type="scheme_page",
        text=(
            "HDFC Mid-Cap Opportunities Direct Plan Expense Ratio is 0.76%. "
            "Exit load 1% within 1 year."
        ),
        claims=["Expense Ratio: 0.76%"],
    )
    session.commit()

    # Simulate upstream failure on refresh (text=None)
    updated = upsert_source_chunks(
        session,
        url=url,
        publisher="AMC",
        scheme_name="HDFC Mid-Cap Opportunities Fund",
        doc_type="scheme_page",
        text=None,
        claims=[],
    )
    session.commit()
    assert updated.fetch_status == "refresh_failed"
    chunks = session.scalars(
        select(OfficialCorpusChunk).where(OfficialCorpusChunk.source_id == updated.id)
    ).all()
    assert len(chunks) == 1
    assert "0.76%" in chunks[0].chunk_text


def test_corpus_refresh_and_sources_api_end_to_end(
    isolated_db_session: tuple[str, Session],
) -> None:
    _, session = isolated_db_session

    def _handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "www.amfiindia.com" and request.url.path.endswith("NAVAll.txt"):
            return httpx.Response(200, text=_AMFI_SAMPLE, headers={"content-type": "text/plain"})
        if host == "groww.in":
            return httpx.Response(
                200,
                text=(
                    "<html><body><p>Groww charges Rs. 0 fee for KYC and offers "
                    "Direct Mutual Funds.</p></body></html>"
                ),
                headers={"content-type": "text/html"},
            )
        if host == "www.sebi.gov.in":
            return httpx.Response(
                200,
                text=(
                    "<html><body><p>SEBI Mutual Funds Regulation prohibits "
                    "unregistered investment advice.</p></body></html>"
                ),
                headers={"content-type": "text/html"},
            )
        return httpx.Response(
            200,
            text=(
                "<html><body><h1>HDFC Mutual Fund Direct Plan</h1>"
                "<p>Expense ratio is 0.80% for Direct Plan. "
                "Exit load is 1% if redeemed within 1 year. "
                "Minimum SIP is Rs. 100.</p></body></html>"
            ),
            headers={"content-type": "text/html"},
        )

    mock_client = httpx.Client(transport=httpx.MockTransport(_handler), follow_redirects=True)
    summary = refresh_official_corpus(session, client=mock_client)
    assert summary.total_sources >= 4
    assert summary.failed == 0

    client = TestClient(app)
    resp = client.get("/api/sources")
    assert resp.status_code == 200
    sources = resp.json()
    assert len(sources) == summary.total_sources
    assert all(src["fetch_status"] == "ok" and src["chunk_count"] >= 1 for src in sources)


def test_playstore_csv_and_api_scrub_pii_drop_username_and_dedup_spam(
    isolated_db_session: tuple[str, Session],
) -> None:
    _, session = isolated_db_session
    csv_payload = (
        "reviewId,userName,content,score,thumbsUpCount,reviewCreatedVersion,at\n"
        'r1,Rahul Sharma,"KYC failed for my PAN ABCDE1234F call +91 9876543210",'
        "1,5,17.2,2026-11-20\n"
        'r2,Bot1,"Nice app",5,0,17.2,2026-11-20\n'
        'r3,Bot2,"Nice app",5,0,17.2,2026-11-20\n'
    )
    summary = ingest_reviews_csv(session, csv_payload, batch_id="wk-2026-47")
    assert summary.ingested_count == 2
    assert summary.pii_redacted_count == 1
    assert summary.duplicates_skipped == 1

    rows = session.scalars(select(PlayStoreReview)).all()
    joined = " ".join(r.content_redacted for r in rows)
    assert "Rahul Sharma" not in joined
    assert "ABCDE1234F" not in joined
    assert "9876543210" not in joined
    assert "[REDACTED_PAN]" in joined
    assert "[REDACTED_PHONE]" in joined

    client = TestClient(app)
    csv_bytes = (
        b"reviewId,userName,content,score\n"
        b"r4,Priya,Exit load 1% charged on SIP,2\n"
    )
    csv_upload = client.post(
        "/api/reviews/ingest-csv",
        files={"file": ("reviews.csv", csv_bytes, "text/csv")},
    )
    assert csv_upload.status_code == 200
    assert csv_upload.json()["ingested_count"] == 1

    listed = client.get("/api/reviews")
    assert listed.status_code == 200
    assert len(listed.json()) == 3
    assert any("Exit load 1% charged on SIP" in item["content_redacted"] for item in listed.json())

    # Verify SourceRegistry still clean and queryable
    assert session.scalars(select(SourceRegistry)).all() == []
