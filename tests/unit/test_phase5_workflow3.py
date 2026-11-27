from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import (
    ApprovedCanonicalExplainerChunk,
    CanonicalExplainer,
    RecurringQuerySignal,
)
from app.db.session import get_db, get_engine, get_session_factory
from app.main import app
from app.workflows.explainer_promoter import flag_stale_explainers_for_urls
from app.workflows.support_loop import run_support_workflow
from ingestion.common import upsert_source_chunks
from ingestion.playstore_ingestor import ingest_reviews_csv


@pytest.fixture()
def wf3_env(tmp_path: Path) -> Generator[tuple[TestClient, Any], None, None]:
    db_file = tmp_path / "phase5_test.db"
    db_url = f"sqlite:///{db_file}"
    engine = get_engine(db_url)
    Base.metadata.create_all(bind=engine)
    session_factory = get_session_factory(db_url)

    with session_factory() as seed_db:
        upsert_source_chunks(
            seed_db,
            url="https://www.hdfcfund.com/explore/mutual-funds/hdfc-mid-cap-opportunities-fund",
            publisher="AMC",
            scheme_name="HDFC Mid-Cap Opportunities Fund",
            doc_type="scheme_page",
            text=(
                "HDFC Mid-Cap Opportunities Fund Direct Plan charges an expense ratio of 0.76%. "
                "Exit load is 1% if redeemed within 1 year from the date of allotment."
            ),
            claims=["Direct Plan Expense Ratio: 0.76%", "Exit Load: 1% within 1 year"],
            plan_type="Direct",
        )
        upsert_source_chunks(
            seed_db,
            url="https://www.hdfcfund.com/explore/mutual-funds/hdfc-small-cap-fund",
            publisher="AMC",
            scheme_name="HDFC Small Cap Fund",
            doc_type="scheme_page",
            text=(
                "HDFC Small Cap Fund Direct Plan charges an expense ratio of 0.71%. "
                "Exit load is 1% if redeemed within 1 year."
            ),
            claims=["Small Cap Direct Plan Expense Ratio: 0.71%"],
            plan_type="Direct",
        )
        upsert_source_chunks(
            seed_db,
            url="https://groww.in/help/mutual-funds",
            publisher="Groww",
            scheme_name=None,
            doc_type="help_docs",
            text=(
                "Groww offers Direct Mutual Funds with zero commission and Rs. 0 KYC fee. "
                "AMC expense ratios are deducted daily from the scheme NAV."
            ),
            claims=["Zero commission Direct Plans"],
            plan_type="General",
        )
        seed_db.commit()

    def _override_db() -> Generator[Session, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    try:
        yield TestClient(app), session_factory
    finally:
        app.dependency_overrides.clear()


def test_bidirectional_loop_a_and_loop_b_end_to_end(
    wf3_env: tuple[TestClient, Any],
) -> None:
    client, session_factory = wf3_env

    paraphrases = [
        "What is the expense ratio of HDFC Mid-Cap Opportunities Fund?",
        "Tell me the total expense ratio for HDFC Mid-Cap Opportunities Direct Plan.",
        "How much TER does HDFC Mid-Cap Opportunities Fund charge?",
        "What TER applies to HDFC Mid-Cap Opportunities Fund?",
        "Could you confirm the expense ratio on HDFC Mid-Cap Opportunities Fund?",
    ]

    question_ids: list[str] = []
    # First 4 queries must NOT surface the signal
    for q_text in paraphrases[:4]:
        resp = client.post("/api/questions", json={"question": q_text})
        assert resp.status_code == 201
        question_ids.append(resp.json()["id"])

    signals_before = client.get("/api/workflows/signals").json()
    assert len(signals_before) == 1
    assert signals_before[0]["occurrence_count"] == 4
    assert signals_before[0]["surfaced_for_pulse"] is False

    # 5th paraphrased query flips surfaced_for_pulse=True
    fifth = client.post("/api/questions", json={"question": paraphrases[4]})
    assert fifth.status_code == 201
    question_ids.append(fifth.json()["id"])

    surfaced = client.get("/api/workflows/signals", params={"surfaced_only": True}).json()
    assert len(surfaced) == 1
    assert surfaced[0]["occurrence_count"] == 5
    assert surfaced[0]["surfaced_for_pulse"] is True
    assert set(surfaced[0]["question_ids"]) == set(question_ids)

    # Ingest Play Store reviews WITHOUT expense ratio complaints (KYC/Payments/Withdrawals)
    with session_factory() as db:
        ingest_reviews_csv(
            db,
            (
                "reviewId,userName,content,score\n"
                "r1,U1,KYC verification stuck at KRA stage on Groww,1\n"
                "r2,U2,SIP UPI autopay debited from bank account,2\n"
                "r3,U3,Redemption payout took 3 days to settle,3\n"
            ),
            batch_id="wf3-loop-batch",
        )

    # Loop A: Next Weekly Pulse surfaces the 5x/week support signal with all 5 question_ids
    pulse_resp = client.post("/api/workflows/weekly-pulse/run", json={"batch_id": "wf3-loop-batch"})
    assert pulse_resp.status_code == 201
    pulse = pulse_resp.json()
    assert surfaced[0]["id"] in pulse["recurring_signal_ids"]
    assert len(pulse["surfaced_signals"]) == 1
    assert set(pulse["surfaced_signals"][0]["question_ids"]) == set(question_ids)
    assert "Escalated >=5x/wk support signals: 1." in pulse["pulse_markdown"]

    explainer = pulse["explainer"]
    assert explainer is not None
    assert explainer["approval_status"] == "draft"
    assert "HDFC Mid-Cap Opportunities Fund" in explainer["title"]

    # Draft explainer must NOT be reused before human approval (WF3-04)
    pre_approval = client.post(
        "/api/questions",
        json={"question": "What is the expense ratio of HDFC Mid-Cap Opportunities Fund?"},
    )
    assert pre_approval.status_code == 201
    assert pre_approval.json()["draft"]["reused_explainer_id"] is None

    # Loop B: Human approves the Canonical Explainer -> promoted into Namespace 2
    approved = client.post(
        f"/api/explainers/{explainer['id']}/approve",
        json={"actor": "senior_pm"},
    )
    assert approved.status_code == 200
    assert approved.json()["approval_status"] == "approved"
    assert approved.json()["is_active_in_rag"] is True
    assert approved.json()["approved_by"] == "senior_pm"

    with session_factory() as db:
        chunks = db.scalars(
            select(ApprovedCanonicalExplainerChunk).where(
                ApprovedCanonicalExplainerChunk.explainer_id == explainer["id"]
            )
        ).all()
        assert len(chunks) == 1

    # Subsequent matching investor question reuses the approved explainer & increments reuse_count
    post_approval = client.post(
        "/api/questions",
        json={"question": "Please confirm HDFC Mid-Cap Opportunities Fund expense ratio."},
    )
    assert post_approval.status_code == 201
    reused_draft = post_approval.json()["draft"]
    assert reused_draft["reused_explainer_id"] == explainer["id"]
    assert "Flagged: Reused approved canonical explainer." in reused_draft["reviewer_flags"]

    exp_detail = client.get(f"/api/explainers/{explainer['id']}").json()
    assert exp_detail["reuse_count"] == 1

    # Different scheme query must NOT falsely reuse HDFC Mid-Cap explainer
    other_scheme = client.post(
        "/api/questions",
        json={"question": "What is the expense ratio of HDFC Small Cap Fund?"},
    )
    assert other_scheme.status_code == 201
    assert other_scheme.json()["draft"]["reused_explainer_id"] is None

    # Rejecting an approved explainer removes it from RAG immediately (WF3-04)
    rejected = client.post(f"/api/explainers/{explainer['id']}/reject")
    assert rejected.status_code == 200
    assert rejected.json()["approval_status"] == "rejected"
    assert rejected.json()["is_active_in_rag"] is False

    with session_factory() as db:
        remaining_chunks = db.scalars(
            select(ApprovedCanonicalExplainerChunk).where(
                ApprovedCanonicalExplainerChunk.explainer_id == explainer["id"]
            )
        ).all()
        assert remaining_chunks == []

    after_reject = client.post(
        "/api/questions",
        json={"question": "What is the expense ratio of HDFC Mid-Cap Opportunities Fund?"},
    )
    assert after_reject.status_code == 201
    assert after_reject.json()["draft"]["reused_explainer_id"] is None


def test_rolling_7_day_window_expiry_and_entity_separation(
    wf3_env: tuple[TestClient, Any],
) -> None:
    _, session_factory = wf3_env
    now = datetime.now(UTC)

    # WF3-01: 4 queries from 9 days ago must age out when a 5th arrives today
    with session_factory() as db:
        for i in range(4):
            run_support_workflow(
                db,
                f"What is the expense ratio of HDFC Mid-Cap Opportunities Fund? ({i})",
                received_at=now - timedelta(days=9),
            )
        run_support_workflow(
            db,
            "What is the expense ratio of HDFC Mid-Cap Opportunities Fund? (today)",
            received_at=now,
        )
        sigs = db.scalars(
            select(RecurringQuerySignal).order_by(RecurringQuerySignal.window_end.desc())
        ).all()
        assert all(not s.surfaced_for_pulse for s in sigs)
        assert sigs[0].occurrence_count == 1
        assert sigs[0].surfaced_for_pulse is False

        # WF3-02: Different scheme or different intent never falsely merges
        run_support_workflow(
            db,
            "What is the exit load of HDFC Mid-Cap Opportunities Fund?",
            received_at=now,
        )
        run_support_workflow(
            db,
            "What is the exit load of HDFC Small Cap Fund?",
            received_at=now,
        )
        active_sigs = db.scalars(
            select(RecurringQuerySignal).where(
                RecurringQuerySignal.window_end >= now - timedelta(days=7)
            )
        ).all()
        assert len(active_sigs) == 3


def test_identical_burst_flag_and_stale_explainer_reverification(
    wf3_env: tuple[TestClient, Any],
) -> None:
    client, session_factory = wf3_env

    # WF3-03: 5 identical queries retain traceability and note burst phrasing
    for _ in range(5):
        resp = client.post(
            "/api/questions",
            json={"question": "What is the exit load of HDFC Small Cap Fund?"},
        )
        assert resp.status_code == 201
    assert "Burst signal note" in resp.json()["draft"]["routing_note"]

    # WF3-05: Stale explainer detection on source URL hash change
    with session_factory() as db:
        exp = CanonicalExplainer(
            title="HDFC Small Cap Exit Load",
            bullets=["Exit load is 1% if redeemed within 1 year."],
            official_links=[
                "https://www.hdfcfund.com/explore/mutual-funds/hdfc-small-cap-fund",
                "https://groww.in/help/mutual-funds",
            ],
            approval_status="approved",
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id

        flagged = flag_stale_explainers_for_urls(
            db,
            {"https://www.hdfcfund.com/explore/mutual-funds/hdfc-small-cap-fund"},
        )
        db.commit()
        assert exp_id in flagged

    detail = client.get(f"/api/explainers/{exp_id}").json()
    assert detail["needs_reverification"] is True
