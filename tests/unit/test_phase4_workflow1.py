from __future__ import annotations

import csv
import io
from collections.abc import Generator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.base import Base
from app.db.models import ApprovalAction, AuditLog, CanonicalExplainer, PlayStoreReview
from app.db.session import get_db, get_engine, get_session_factory
from app.guardrails.validators import ExplainerValidator, PulseValidator, SourceAllowlistValidator
from app.main import app
from app.mcp_gateway.client import HttpMcpGateway, McpGatewayProtocol, get_mcp_gateway
from app.scheduler.jobs import get_pulse_run_lock, run_scheduled_weekly_pulse
from ingestion.common import upsert_source_chunks
from ingestion.playstore_ingestor import ingest_reviews_csv


def _build_1000_review_csv() -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["reviewId", "userName", "content", "score", "thumbsUpCount", "reviewCreatedVersion", "at"]
    )
    templates = [
        (
            "KYC verification is stuck at KRA step for 5 days on Groww, please fix eKYC flow #{i}.",
            1,
        ),
        (
            "Confused about HDFC Mid-Cap Direct Plan 0.76% expense ratio vs exit load 1% #{i}.",
            2,
        ),
        (
            "SIP UPI autopay money debited from bank but mutual fund units not allotted yet #{i}.",
            2,
        ),
        (
            "Redemption withdrawal payout took 3 working days to reach bank account #{i}.",
            3,
        ),
        (
            "Capital gain tax statement PDF download fails when checking folio ELSS #{i}.",
            2,
        ),
        (
            "KYC atak gaya bhai 😤 paisa deduct ho gaya SIP mandate se #{i}",
            1,
        ),
    ]
    for i in range(980):
        tmpl, score = templates[i % len(templates)]
        content = tmpl.format(i=i)
        if i == 0:
            content += " Call +91 9876543210 PAN ABCDE1234F"
        writer.writerow([f"rev-{i}", f"User {i}", content, score, i % 7, "18.1", "2026-11-20"])
    # Add 20 identical spam duplicates (total = 1,000 rows in CSV)
    for j in range(20):
        writer.writerow(
            [f"spam-{j}", f"Bot {j}", "Bad app worst experience ever", 1, 0, "18.1", "2026-11-20"]
        )
    return buf.getvalue()


@pytest.fixture()
def wf1_env(
    tmp_path: Path,
) -> Generator[tuple[TestClient, Any, list[dict[str, Any]], dict[str, bool]], None, None]:
    db_file = tmp_path / "phase4_test.db"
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
                "HDFC Mid-Cap Opportunities Fund Direct Plan has an expense ratio of 0.76%. "
                "Exit load is 1% if redeemed within 1 year of allotment."
            ),
            claims=["Direct Plan Expense Ratio: 0.76%", "Exit Load: 1% within 1 year"],
            plan_type="Direct",
        )
        upsert_source_chunks(
            seed_db,
            url="https://groww.in/help/mutual-funds",
            publisher="Groww",
            scheme_name=None,
            doc_type="help_docs",
            text=(
                "Groww charges Rs. 0 fee to process mutual fund KYC and offers Direct Plans. "
                "SIP UPI autopay allotments typically reflect within T+1 to T+2 business days."
            ),
            claims=["KYC Fee: Rs. 0", "Direct Mutual Funds zero commission"],
            plan_type="General",
        )
        upsert_source_chunks(
            seed_db,
            url="https://www.amfiindia.com/net-asset-value/nav-download",
            publisher="AMFI",
            scheme_name=None,
            doc_type="portal",
            text="AMFI guidelines define NAV cutoff timings and KYC KRA verification rules.",
            claims=["AMFI NAV and KYC compliance"],
            plan_type="General",
        )
        seed_db.commit()

    mcp_calls: list[dict[str, Any]] = []
    mcp_fail_flags = {"google_docs": False, "gmail": False}

    def _mcp_handler(request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content.decode("utf-8"))
        tool_name = body["params"]["name"]
        mcp_calls.append({"url": str(request.url), "tool": tool_name, "body": body})
        if tool_name == "google_docs.append" and mcp_fail_flags["google_docs"]:
            return httpx.Response(503, json={"error": {"message": "Google Docs MCP timeout"}})
        if tool_name == "gmail.create_draft" and mcp_fail_flags["gmail"]:
            return httpx.Response(401, json={"error": {"message": "Gmail OAuth token expired"}})
        return httpx.Response(
            200,
            json={"jsonrpc": "2.0", "id": body["id"], "result": {"id": "ext-1"}},
        )

    mock_http_client = httpx.Client(transport=httpx.MockTransport(_mcp_handler))
    test_settings = Settings(
        DATABASE_URL=db_url,
        GOOGLE_DOC_TARGET_ID="gdoc-target-001",
        GMAIL_DRAFT_RECIPIENT="growth-leads@groww.in",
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

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_mcp_gateway] = _override_mcp
    try:
        yield TestClient(app), session_factory, mcp_calls, mcp_fail_flags
    finally:
        app.dependency_overrides.clear()
        mock_http_client.close()


def test_1000_review_csv_weekly_pulse_and_granular_mcp_isolation(
    wf1_env: tuple[TestClient, Any, list[dict[str, Any]], dict[str, bool]],
) -> None:
    client, session_factory, mcp_calls, mcp_fail_flags = wf1_env

    # 1. Ingest 1,000-row CSV (with PII + spam + Hinglish emoji reviews)
    csv_text = _build_1000_review_csv()
    with session_factory() as db:
        ingest_summary = ingest_reviews_csv(db, csv_text, batch_id="wk-2026-47")
    assert ingest_summary.ingested_count == 981  # 980 unique + 1 unique spam copy
    assert ingest_summary.duplicates_skipped == 19
    assert ingest_summary.pii_redacted_count == 1

    # 2. Trigger Workflow 1 up to the Human Approval Gate
    run_resp = client.post("/api/workflows/weekly-pulse/run", json={"batch_id": "wk-2026-47"})
    assert run_resp.status_code == 201
    pulse_data = run_resp.json()

    assert pulse_data["status"] == "pending_approval"
    assert pulse_data["is_sparse"] is False
    assert len(pulse_data["themes"]) <= 5
    top_3 = [t for t in pulse_data["themes"] if t["is_top_3"]]
    assert len(top_3) == 3
    assert len(pulse_data["verbatim_quotes"]) == 3
    assert len(pulse_data["action_ideas"]) == 3
    assert len(pulse_data["pulse_markdown"].split()) <= 250

    # Verify exact substring traceability & zero PII in quotes
    with session_factory() as db:
        reviews = {r.id: r.content_redacted for r in db.scalars(select(PlayStoreReview)).all()}
        pulse_check = PulseValidator().validate(
            pulse_markdown=pulse_data["pulse_markdown"],
            top_themes=[t["theme_name"] for t in top_3],
            verbatim_quotes=pulse_data["verbatim_quotes"],
            action_ideas=pulse_data["action_ideas"],
            review_texts_by_id=reviews,
        )
        assert pulse_check.is_valid, pulse_check.errors
        joined_reviews = " ".join(reviews.values())
        assert "ABCDE1234F" not in joined_reviews
        assert "9876543210" not in joined_reviews

    # Verify Canonical Explainer obeys <=6 bullets, 2 official links, and draft status
    explainer = pulse_data["explainer"]
    assert explainer is not None
    assert explainer["approval_status"] == "draft"
    exp_check = ExplainerValidator(allowlist=SourceAllowlistValidator()).validate(
        bullets=explainer["bullets"],
        official_links=explainer["official_links"],
    )
    assert exp_check.is_valid, exp_check.errors

    # Verify 2 independent pending MCP approval actions staged
    actions = pulse_data["approval_actions"]
    assert len(actions) == 2
    by_type = {a["action_type"]: a for a in actions}
    assert set(by_type.keys()) == {"google_doc_append", "gmail_draft"}
    assert by_type["google_doc_append"]["status"] == "pending"
    assert by_type["gmail_draft"]["status"] == "pending"

    # Verify GET /api/pulses/latest & GET /api/approvals/pending
    latest = client.get("/api/pulses/latest")
    assert latest.status_code == 200
    assert latest.json()["id"] == pulse_data["id"]
    pending = client.get("/api/approvals/pending")
    assert pending.status_code == 200
    assert len(pending.json()) == 2

    # 3. Stale TOCTOU content_hash mismatch returns 409 without calling MCP (STA-02)
    doc_action = by_type["google_doc_append"]
    gmail_action = by_type["gmail_draft"]
    stale_resp = client.post(
        f"/api/approvals/{doc_action['id']}/approve",
        json={"content_hash": "0" * 64},
    )
    assert stale_resp.status_code == 409
    assert len(mcp_calls) == 0

    # 4. Approve ONLY google_doc_append -> Gmail draft MUST stay pending (STA-03)
    approve_doc = client.post(
        f"/api/approvals/{doc_action['id']}/approve",
        json={"content_hash": doc_action["content_hash"]},
    )
    assert approve_doc.status_code == 200
    assert approve_doc.json()["status"] == "executed"
    assert approve_doc.json()["executed_at"] is not None
    assert len(mcp_calls) == 1
    assert mcp_calls[0]["tool"] == "google_docs.append"

    pending_after = client.get("/api/approvals/pending").json()
    assert len(pending_after) == 1
    assert pending_after[0]["id"] == gmail_action["id"]
    assert pending_after[0]["status"] == "pending"

    # 5. Double-click approve on executed action returns 409 with zero extra MCP call (STA-01)
    dup_resp = client.post(f"/api/approvals/{doc_action['id']}/approve")
    assert dup_resp.status_code == 409
    assert len(mcp_calls) == 1

    # 6. Partial MCP failure on gmail_draft marks ONLY gmail_draft failed, then retry (STA-04)
    mcp_fail_flags["gmail"] = True
    fail_gmail = client.post(
        f"/api/approvals/{gmail_action['id']}/approve",
        json={"content_hash": gmail_action["content_hash"]},
    )
    assert fail_gmail.status_code == 200
    assert fail_gmail.json()["status"] == "failed"
    assert "401" in (fail_gmail.json()["error_message"] or "")

    mcp_fail_flags["gmail"] = False
    retry_gmail = client.post(
        f"/api/approvals/{gmail_action['id']}/retry",
        json={"content_hash": gmail_action["content_hash"]},
    )
    assert retry_gmail.status_code == 200
    assert retry_gmail.json()["status"] == "executed"
    assert mcp_calls[-1]["tool"] == "gmail.create_draft"
    assert mcp_calls[-1]["body"]["params"]["arguments"]["send"] is False

    # Verify audit_logs recorded every transition
    with session_factory() as db:
        logs = db.scalars(select(AuditLog)).all()
        event_types = {log.event_type for log in logs}
        assert {
            "weekly_pulse_created",
            "approval_action_staged",
            "approval_action_executed",
            "approval_action_failed",
        }.issubset(event_types)


def test_approval_edit_pii_guard_and_reject_isolation(
    wf1_env: tuple[TestClient, Any, list[dict[str, Any]], dict[str, bool]],
) -> None:
    client, session_factory, mcp_calls, _ = wf1_env

    with session_factory() as db:
        ingest_reviews_csv(
            db,
            (
                "reviewId,userName,content,score\n"
                "a1,U1,KYC verification stuck at KRA step for mutual funds,1\n"
                "a2,U2,Expense ratio of Direct Plan vs Regular Plan unclear,2\n"
                "a3,U3,SIP payment debited but order pending in app,2\n"
                "a4,U4,Redemption payout took extra days to credit,3\n"
            ),
            batch_id="reject-batch",
        )

    pulse_data = client.post(
        "/api/workflows/weekly-pulse/run", json={"batch_id": "reject-batch"}
    ).json()
    by_type = {a["action_type"]: a for a in pulse_data["approval_actions"]}
    doc_action = by_type["google_doc_append"]
    gmail_action = by_type["gmail_draft"]

    # Rejecting PII in PATCH edit
    bad_edit = client.patch(
        f"/api/approvals/{gmail_action['id']}",
        json={"target_ref": "9876543210"},
    )
    assert bad_edit.status_code == 422

    # Valid edit updates content_hash for gmail_draft only
    good_payload = dict(gmail_action["payload_snapshot"])
    good_payload["subject"] = "[NexusIQ] Edited Weekly Pulse Subject"
    good_edit = client.patch(
        f"/api/approvals/{gmail_action['id']}",
        json={"payload_snapshot": good_payload},
    )
    assert good_edit.status_code == 200
    assert good_edit.json()["content_hash"] != gmail_action["content_hash"]

    # Reject gmail_draft -> zero MCP calls, doc_action stays pending (STA-06)
    rej = client.post(f"/api/approvals/{gmail_action['id']}/reject")
    assert rej.status_code == 200
    assert rej.json()["status"] == "rejected"
    assert len(mcp_calls) == 0

    with session_factory() as db:
        doc_row = db.get(ApprovalAction, doc_action["id"])
        assert doc_row is not None
        assert doc_row.status == "pending"


def test_sparse_batch_and_technical_only_not_applicable_explainer(
    wf1_env: tuple[TestClient, Any, list[dict[str, Any]], dict[str, bool]],
) -> None:
    client, session_factory, _, _ = wf1_env

    # WF1-01 + WF1-05: 2 pure technical crash reviews only
    with session_factory() as db:
        ingest_reviews_csv(
            db,
            (
                "reviewId,userName,content,score\n"
                "t1,U1,App freezes on login screen right after Android 15 update,1\n"
                "t2,U2,App crashes repeatedly when opening homescreen after latest update,1\n"
            ),
            batch_id="tech-crash-batch",
        )

    resp = client.post("/api/workflows/weekly-pulse/run", json={"batch_id": "tech-crash-batch"})
    assert resp.status_code == 201
    data = resp.json()
    assert data["is_sparse"] is True
    assert len(data["themes"]) <= 3
    assert len(data["verbatim_quotes"]) == 2
    assert data["explainer"]["approval_status"] == "not_applicable"

    with session_factory() as db:
        exp = db.get(CanonicalExplainer, data["explainer"]["id"])
        assert exp is not None
        assert exp.approval_status == "not_applicable"


def test_scheduler_job_and_overlap_lock_protection(
    wf1_env: tuple[TestClient, Any, list[dict[str, Any]], dict[str, bool]],
) -> None:
    client, session_factory, _, _ = wf1_env

    with session_factory() as db:
        ingest_reviews_csv(
            db,
            (
                "reviewId,userName,content,score\n"
                "s1,U1,KYC verification stuck in review for days,1\n"
                "s2,U2,Direct plan expense ratio 0.76% confusion,2\n"
                "s3,U3,SIP UPI autopay debited twice this month,1\n"
            ),
            batch_id="sched-batch",
        )

    # Overlapping lock prevents concurrent execution (OPS-01)
    lock = get_pulse_run_lock()
    with lock.acquire("batch:sched-batch"):
        conflict = client.post("/api/workflows/weekly-pulse/run", json={"batch_id": "sched-batch"})
        assert conflict.status_code == 409

    # Scheduled job runs autonomously up to Human Approval Gate
    job_result = run_scheduled_weekly_pulse(session_factory=session_factory)
    assert job_result.executed is True
    assert job_result.pulse_id is not None
    assert len(job_result.staged_action_ids) == 2
