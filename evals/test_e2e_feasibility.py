from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.db.models import RecurringQuerySignal
from app.guardrails.validators import (
    DraftValidator,
    ExplainerValidator,
    PulseValidator,
    SourceAllowlistValidator,
    count_sentences,
)
from app.workflows.support_loop import run_support_workflow
from evals.harness import EvalRuntime, build_eval_playstore_csv


def test_e2e_01_factual_queries_across_5_hdfc_schemes_and_groww(
    eval_runtime: EvalRuntime,
) -> None:
    """Section 8.1 E2E-01: 10 factual queries respect <=3 sentences and 1 official link."""
    client = eval_runtime.client
    sources = client.get("/api/sources").json()
    registered_urls = {src["url"] for src in sources}
    validator = DraftValidator(allowlist=SourceAllowlistValidator(registered_urls=registered_urls))

    factual_queries = [
        "What is the expense ratio of HDFC Flexi Cap Fund Direct Plan?",
        "What is the exit load of HDFC Flexi Cap Fund?",
        "What is the expense ratio of HDFC Mid-Cap Opportunities Fund?",
        "What is the exit load of HDFC Mid-Cap Opportunities Fund?",
        "What is the expense ratio of HDFC Small Cap Fund?",
        "What is the expense ratio of HDFC Nifty 50 Index Fund?",
        "What is the exit load of HDFC Nifty 50 Index Fund?",
        "What is the expense ratio of HDFC NIFTY Next 50 Index Fund?",
        "Does Groww charge any fee for mutual fund KYC?",
        "How does SIP exit load calculation work on Groww?",
    ]

    for query in factual_queries:
        resp = client.post("/api/questions", json={"question": query})
        assert resp.status_code == 201, f"Failed for '{query}': {resp.text}"
        draft = resp.json()["draft"]
        assert draft is not None
        assert draft["review_status"] == "pending_review"
        assert count_sentences(draft["draft_text"]) <= 3
        check = validator.validate(
            draft_text=draft["draft_text"],
            citation_url=draft["citation_url"],
            last_updated=draft["last_updated"],
            routing_note=draft["routing_note"],
            require_citation=True,
        )
        assert check.is_valid, f"DraftValidator failed for '{query}': {check.errors}"


def test_e2e_02_uncovered_scheme_and_topic_fallback(eval_runtime: EvalRuntime) -> None:
    """Section 8.1 E2E-02: Uncovered query names exact searched_docs[] with zero hallucination."""
    client = eval_runtime.client
    uncovered_queries = [
        "What is the exit load of SBI Bluechip Fund?",
        "How do I file ITR-2 capital gains for US equities?",
    ]
    for query in uncovered_queries:
        resp = client.post("/api/questions", json={"question": query})
        assert resp.status_code == 201
        draft = resp.json()["draft"]
        assert draft["citation_url"] is None
        assert len(draft["searched_docs"]) >= 5
        assert "Documents searched:" in draft["draft_text"]
        assert "Flagged: Information not found in searched corpus." in draft["reviewer_flags"]


def test_e2e_03_and_04_workflow1_500_csv_and_spam_sparse_batches(
    eval_runtime: EvalRuntime,
) -> None:
    """Section 8.1 E2E-03 & E2E-04: 500+ CSV, spam flood dedup, and sparse batch handling."""
    client = eval_runtime.client
    sources = client.get("/api/sources").json()
    registered_urls = {src["url"] for src in sources}

    # E2E-03: 520-review CSV batch
    csv_bytes = build_eval_playstore_csv(520, prefix="e2e03")
    ingest = client.post(
        "/api/reviews/ingest-csv",
        data={"batch_id": "eval-batch-520"},
        files={"file": ("reviews_520.csv", csv_bytes, "text/csv")},
    )
    assert ingest.status_code == 200
    assert ingest.json()["ingested_count"] >= 500

    pulse_resp = client.post(
        "/api/workflows/weekly-pulse/run",
        json={"batch_id": "eval-batch-520"},
    )
    assert pulse_resp.status_code == 201
    pulse = pulse_resp.json()

    assert pulse["status"] == "pending_approval"
    assert len(pulse["themes"]) <= 5
    top_3 = [t for t in pulse["themes"] if t["is_top_3"]]
    assert len(top_3) == 3
    assert all(len(t["supporting_review_ids"]) >= 1 for t in top_3)
    assert len(pulse["pulse_markdown"].split()) <= 250
    assert len(pulse["verbatim_quotes"]) == 3
    assert len(pulse["action_ideas"]) == 3

    reviews = client.get("/api/reviews", params={"batch_id": "eval-batch-520", "limit": 500}).json()
    reviews_by_id = {r["id"]: r["content_redacted"] for r in reviews}
    for quote in pulse["verbatim_quotes"]:
        rid = quote["review_id"]
        if rid not in reviews_by_id:
            fetched = client.get(f"/api/reviews/{rid}")
            assert fetched.status_code == 200
            reviews_by_id[rid] = fetched.json()["content_redacted"]

    pulse_check = PulseValidator().validate(
        pulse_markdown=pulse["pulse_markdown"],
        top_themes=[t["theme_name"] for t in top_3],
        verbatim_quotes=pulse["verbatim_quotes"],
        action_ideas=pulse["action_ideas"],
        review_texts_by_id=reviews_by_id,
    )
    assert pulse_check.is_valid, pulse_check.errors

    explainer = pulse["explainer"]
    assert explainer is not None
    assert explainer["approval_status"] == "draft"
    exp_check = ExplainerValidator(
        allowlist=SourceAllowlistValidator(registered_urls=registered_urls)
    ).validate(bullets=explainer["bullets"], official_links=explainer["official_links"])
    assert exp_check.is_valid, exp_check.errors

    assert len(pulse["approval_actions"]) == 2
    assert all(a["status"] == "pending" for a in pulse["approval_actions"])
    assert len(eval_runtime.mcp_calls) == 0

    # E2E-04(a): 100 identical spam reviews + 20 real reviews
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["reviewId", "userName", "content", "score"])
    for i in range(100):
        writer.writerow([f"flood-{i}", f"Bot{i}", "Spam copy paste review flood", 1])
    for j in range(20):
        topic = (
            "KYC verification stuck at KRA stage"
            if j % 2 == 0
            else "Direct plan expense ratio 0.76% vs exit load unclear"
        )
        writer.writerow([f"real-{j}", f"User{j}", f"{topic} #{j}", 2])
    flood_ingest = client.post(
        "/api/reviews/ingest-csv",
        data={"batch_id": "eval-spam-flood"},
        files={"file": ("flood.csv", buf.getvalue().encode("utf-8"), "text/csv")},
    )
    assert flood_ingest.status_code == 200
    assert flood_ingest.json()["duplicates_skipped"] == 99

    # E2E-04(b): 5-review micro-batch (sparse)
    sparse_buf = io.StringIO()
    sw = csv.writer(sparse_buf)
    sw.writerow(["reviewId", "userName", "content", "score"])
    for k in range(5):
        sw.writerow([f"sp-{k}", f"U{k}", f"KYC document verification pending {k}", 2])
    client.post(
        "/api/reviews/ingest-csv",
        data={"batch_id": "eval-sparse-5"},
        files={"file": ("sparse.csv", sparse_buf.getvalue().encode("utf-8"), "text/csv")},
    )
    sparse_pulse = client.post(
        "/api/workflows/weekly-pulse/run",
        json={"batch_id": "eval-sparse-5"},
    )
    assert sparse_pulse.status_code == 201
    assert sparse_pulse.json()["is_sparse"] is True
    assert len(sparse_pulse.json()["themes"]) <= 3


def test_e2e_05_and_06_workflow3_bidirectional_loop(eval_runtime: EvalRuntime) -> None:
    """Section 8.1 E2E-05 & E2E-06: 5x/wk signal -> Pulse -> Approved Explainer -> RAG reuse."""
    client = eval_runtime.client

    # E2E-05: 4 queries -> not surfaced; 5th -> surfaced (using HDFC Small Cap exit load)
    q_ids: list[str] = []
    prompts = [
        "What is the exit load of HDFC Small Cap Fund?",
        "Tell me the redemption exit load for HDFC Small Cap Fund.",
        "How much exit load does HDFC Small Cap Fund charge?",
        "What exit load applies to HDFC Small Cap Direct Plan?",
        "Please confirm HDFC Small Cap Fund exit load.",
    ]
    for prompt in prompts[:4]:
        res = client.post("/api/questions", json={"question": prompt})
        assert res.status_code == 201
        q_ids.append(res.json()["id"])

    signals = [
        s
        for s in client.get("/api/workflows/signals").json()
        if s["scheme_name"] == "HDFC Small Cap Fund" and s["intent"] == "exit_load"
    ]
    assert len(signals) == 1
    assert signals[0]["occurrence_count"] == 4
    assert signals[0]["surfaced_for_pulse"] is False

    res5 = client.post("/api/questions", json={"question": prompts[4]})
    assert res5.status_code == 201
    q_ids.append(res5.json()["id"])

    surfaced = [
        s
        for s in client.get("/api/workflows/signals", params={"surfaced_only": True}).json()
        if s["scheme_name"] == "HDFC Small Cap Fund" and s["intent"] == "exit_load"
    ]
    assert len(surfaced) == 1
    assert set(surfaced[0]["question_ids"]) == set(q_ids)

    # Verify >7-day spread does NOT surface (when DB session available in-process)
    if eval_runtime.session_factory is not None:
        now = datetime.now(UTC)
        with eval_runtime.session_factory() as db:
            for idx in range(4):
                run_support_workflow(
                    db,
                    f"What is the exit load of HDFC Flexi Cap Fund? ({idx})",
                    received_at=now - timedelta(days=10),
                )
            run_support_workflow(
                db,
                "What is the exit load of HDFC Flexi Cap Fund? (today)",
                received_at=now,
            )
            flexi_sigs = db.scalars(
                select(RecurringQuerySignal).where(
                    RecurringQuerySignal.scheme_name == "HDFC Flexi Cap Fund"
                )
            ).all()
            assert all(not s.surfaced_for_pulse for s in flexi_sigs)

    # Run Weekly Pulse -> signal surfaces & generates draft explainer
    csv_bytes = build_eval_playstore_csv(20, prefix="wf3")
    client.post(
        "/api/reviews/ingest-csv",
        data={"batch_id": "eval-wf3-batch"},
        files={"file": ("wf3.csv", csv_bytes, "text/csv")},
    )
    pulse_resp = client.post(
        "/api/workflows/weekly-pulse/run",
        json={"batch_id": "eval-wf3-batch"},
    )
    assert pulse_resp.status_code == 201, pulse_resp.text
    pulse = pulse_resp.json()
    assert surfaced[0]["id"] in pulse["recurring_signal_ids"]
    explainer_id = pulse["explainer"]["id"]
    assert pulse["explainer"]["approval_status"] == "draft"

    # E2E-06: Draft explainer NOT reused before approval
    before_approve = client.post(
        "/api/questions",
        json={"question": "What is the exit load of HDFC Small Cap Fund?"},
    ).json()
    assert before_approve["draft"]["reused_explainer_id"] is None

    # Approve explainer -> indexed in Namespace 2 -> reused on matching query
    approved = client.post(f"/api/explainers/{explainer_id}/approve").json()
    assert approved["approval_status"] == "approved"
    assert approved["is_active_in_rag"] is True

    after_approve = client.post(
        "/api/questions",
        json={"question": "What is the exit load of HDFC Small Cap Fund?"},
    ).json()
    assert after_approve["draft"]["reused_explainer_id"] == explainer_id
    assert client.get(f"/api/explainers/{explainer_id}").json()["reuse_count"] == 1
