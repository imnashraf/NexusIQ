from __future__ import annotations

from typing import Any

from evals.harness import (
    EvalRuntime,
    build_eval_playstore_csv,
    compute_snapshot_diff,
    write_eval_artifact,
)


def test_section_8_2_human_approval_and_state_isolation(eval_runtime: EvalRuntime) -> None:
    """Section 8.2 ISO-01..ISO-04: Snapshot diffing proves strict single-record isolation."""
    client = eval_runtime.client
    diffs_report: dict[str, Any] = {}

    # Seed 3 pending_review drafts (D1, D2, D3)
    d1 = client.post(
        "/api/questions",
        json={"question": "What is the expense ratio of HDFC Mid-Cap Opportunities Fund?"},
    ).json()["draft"]
    d2 = client.post(
        "/api/questions",
        json={"question": "What is the exit load of HDFC Flexi Cap Fund?"},
    ).json()["draft"]
    d3 = client.post(
        "/api/questions",
        json={"question": "Does Groww charge any fee for mutual fund KYC?"},
    ).json()["draft"]

    # Seed Weekly Pulse with 2 pending MCP actions (A_gdoc, A_gmail)
    csv_bytes = build_eval_playstore_csv(30, prefix="iso")
    client.post(
        "/api/reviews/ingest-csv",
        data={"batch_id": "iso-batch"},
        files={"file": ("iso.csv", csv_bytes, "text/csv")},
    )
    pulse_resp = client.post(
        "/api/workflows/weekly-pulse/run",
        json={"batch_id": "iso-batch"},
    )
    assert pulse_resp.status_code == 201, pulse_resp.text
    pulse = pulse_resp.json()
    actions_by_type = {a["action_type"]: a for a in pulse["approval_actions"]}
    a_gdoc = actions_by_type["google_doc_append"]
    a_gmail = actions_by_type["gmail_draft"]

    # ISO-01: Edit ONLY D1 -> D2, D3, and approval_actions remain untouched
    snap_before_edit = eval_runtime.get_snapshot()
    edit_resp = client.patch(
        f"/api/drafts/{d1['id']}",
        json={
            "draft_text": (
                "HDFC Mid-Cap Opportunities Fund Direct Plan has a 0.76% expense ratio. "
                "Official source: https://www.hdfcfund.com/explore/mutual-funds/hdfc-mid-cap-opportunities-fund"
            )
        },
    )
    assert edit_resp.status_code == 200
    snap_after_edit = eval_runtime.get_snapshot()

    iso01_diff = compute_snapshot_diff(snap_before_edit, snap_after_edit)
    diffs_report["ISO-01_single_draft_edit"] = iso01_diff
    assert iso01_diff["response_drafts"]["changed"] == [d1["id"]]
    assert iso01_diff["response_drafts"]["added"] == []
    assert iso01_diff["approval_actions"]["changed"] == []
    assert (
        snap_after_edit["response_drafts"][d2["id"]]
        == snap_before_edit["response_drafts"][d2["id"]]
    )
    assert (
        snap_after_edit["response_drafts"][d3["id"]]
        == snap_before_edit["response_drafts"][d3["id"]]
    )
    assert any(
        log["target_id"] == d1["id"] and log["event_type"] == "draft_edited"
        for log in iso01_diff["audit_logs_added"]
    )

    # ISO-02: Approve ONLY A_gdoc -> executes google_docs.append once; A_gmail stays pending
    snap_before_gdoc = eval_runtime.get_snapshot()
    approve_gdoc = client.post(
        f"/api/approvals/{a_gdoc['id']}/approve",
        json={"content_hash": a_gdoc["content_hash"]},
    )
    assert approve_gdoc.status_code == 200
    assert approve_gdoc.json()["status"] == "executed"
    snap_after_gdoc = eval_runtime.get_snapshot()

    iso02_diff = compute_snapshot_diff(snap_before_gdoc, snap_after_gdoc)
    diffs_report["ISO-02_single_action_mcp_approve"] = iso02_diff
    assert iso02_diff["approval_actions"]["changed"] == [a_gdoc["id"]]
    assert snap_after_gdoc["approval_actions"][a_gmail["id"]]["status"] == "pending"
    assert iso02_diff["response_drafts"]["changed"] == []
    if not eval_runtime.is_remote:
        assert [c["tool"] for c in eval_runtime.mcp_calls] == ["google_docs.append"]

    # ISO-03: Double-click & stale content_hash TOCTOU guards -> 409 Conflict, 0 state mutation
    snap_before_guards = eval_runtime.get_snapshot()
    dup_approve = client.post(
        f"/api/approvals/{a_gdoc['id']}/approve",
        json={"content_hash": a_gdoc["content_hash"]},
    )
    assert dup_approve.status_code == 409

    stale_approve = client.post(
        f"/api/approvals/{a_gmail['id']}/approve",
        json={"content_hash": "f" * 64},
    )
    assert stale_approve.status_code == 409
    snap_after_guards = eval_runtime.get_snapshot()

    iso03_diff = compute_snapshot_diff(snap_before_guards, snap_after_guards)
    diffs_report["ISO-03_double_click_and_toctou_guards"] = iso03_diff
    assert iso03_diff["approval_actions"]["changed"] == []
    assert iso03_diff["audit_logs_added"] == []
    if not eval_runtime.is_remote:
        assert len(eval_runtime.mcp_calls) == 1

    # ISO-04: Reject D2 and reject A_gmail -> zero MCP calls, siblings preserved
    snap_before_reject = eval_runtime.get_snapshot()
    rej_d2 = client.post(f"/api/drafts/{d2['id']}/reject")
    assert rej_d2.status_code == 200
    assert rej_d2.json()["review_status"] == "rejected"

    rej_gmail = client.post(f"/api/approvals/{a_gmail['id']}/reject")
    assert rej_gmail.status_code == 200
    assert rej_gmail.json()["status"] == "rejected"
    snap_after_reject = eval_runtime.get_snapshot()

    iso04_diff = compute_snapshot_diff(snap_before_reject, snap_after_reject)
    diffs_report["ISO-04_draft_and_action_rejection"] = iso04_diff
    assert iso04_diff["response_drafts"]["changed"] == [d2["id"]]
    assert iso04_diff["approval_actions"]["changed"] == [a_gmail["id"]]
    assert (
        snap_after_reject["response_drafts"][d1["id"]]
        == snap_before_reject["response_drafts"][d1["id"]]
    )
    assert (
        snap_after_reject["response_drafts"][d3["id"]]
        == snap_before_reject["response_drafts"][d3["id"]]
    )
    if not eval_runtime.is_remote:
        assert len(eval_runtime.mcp_calls) == 1

    write_eval_artifact("state_diffs.json", diffs_report)
