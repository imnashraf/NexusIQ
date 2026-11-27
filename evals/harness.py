from __future__ import annotations

import csv
import io
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.logging_config import PiiRedactingFilter
from ingestion.common import upsert_source_chunks

ARTIFACTS_DIR = Path(__file__).resolve().parent / "artifacts"


class MemoryLogCaptureHandler(logging.Handler):
    """Captures formatted application logs with PII redaction filter applied."""

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.lines: list[str] = []
        self.addFilter(PiiRedactingFilter())

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


@dataclass
class EvalRuntime:
    """Unified evaluation runtime targeting either live NEXUSIQ_BASE_URL or TestClient."""

    client: Any
    is_remote: bool
    session_factory: Any | None = None
    mcp_calls: list[dict[str, Any]] = field(default_factory=list)
    log_handler: MemoryLogCaptureHandler | None = None

    def get_snapshot(self) -> dict[str, Any]:
        resp = self.client.get("/api/state/snapshot")
        assert resp.status_code == 200, resp.text
        return dict(resp.json())

    def captured_logs_text(self) -> str:
        if self.log_handler is None:
            return ""
        return "\n".join(self.log_handler.lines)


def seed_verified_official_corpus(session: Session) -> None:
    """Populate the 5 verified HDFC schemes + AMFI + SEBI + Groww baseline corpus."""
    official_docs: tuple[dict[str, Any], ...] = (
        {
            "url": "https://www.hdfcfund.com/explore/mutual-funds/hdfc-flexi-cap-fund",
            "publisher": "AMC",
            "scheme_name": "HDFC Flexi Cap Fund",
            "doc_type": "scheme_page",
            "plan_type": "Direct",
            "text": (
                "HDFC Flexi Cap Fund Direct Plan charges a Total Expense Ratio (TER) of 0.78%. "
                "Exit load is 1% if redeemed or switched out within 1 year from allotment; "
                "nil after 1 year. Minimum SIP and lumpsum investment is Rs. 100."
            ),
            "claims": [
                "Direct Plan Expense Ratio: 0.78%",
                "Exit Load: 1% within 1 year, Nil thereafter",
                "Minimum SIP: Rs. 100",
            ],
        },
        {
            "url": "https://www.hdfcfund.com/explore/mutual-funds/hdfc-mid-cap-opportunities-fund",
            "publisher": "AMC",
            "scheme_name": "HDFC Mid-Cap Opportunities Fund",
            "doc_type": "scheme_page",
            "plan_type": "Direct",
            "text": (
                "HDFC Mid-Cap Opportunities Fund Direct Plan charges an expense ratio of 0.76%. "
                "Exit load is 1% if units are redeemed within 1 year from the date of allotment. "
                "Minimum SIP investment is Rs. 100."
            ),
            "claims": [
                "Direct Plan Expense Ratio: 0.76%",
                "Exit Load: 1% within 1 year",
                "Minimum SIP: Rs. 100",
            ],
        },
        {
            "url": "https://www.hdfcfund.com/explore/mutual-funds/hdfc-small-cap-fund",
            "publisher": "AMC",
            "scheme_name": "HDFC Small Cap Fund",
            "doc_type": "scheme_page",
            "plan_type": "Direct",
            "text": (
                "HDFC Small Cap Fund Direct Plan has an expense ratio of 0.71%. "
                "Exit load is 1% if redeemed within 1 year of unit allotment. "
                "Minimum SIP amount is Rs. 100."
            ),
            "claims": [
                "Direct Plan Expense Ratio: 0.71%",
                "Exit Load: 1% within 1 year",
            ],
        },
        {
            "url": "https://www.hdfcfund.com/explore/mutual-funds/hdfc-nifty-50-index-fund",
            "publisher": "AMC",
            "scheme_name": "HDFC Nifty 50 Index Fund",
            "doc_type": "scheme_page",
            "plan_type": "Direct",
            "text": (
                "HDFC Nifty 50 Index Fund Direct Plan has an expense ratio of 0.20%. "
                "Exit load is 0.25% if redeemed within 3 days from allotment; nil after 3 days. "
                "Minimum SIP is Rs. 100."
            ),
            "claims": [
                "Direct Plan Expense Ratio: 0.20%",
                "Exit Load: 0.25% within 3 days",
            ],
        },
        {
            "url": "https://www.hdfcfund.com/explore/mutual-funds/hdfc-nifty-next-50-index-fund",
            "publisher": "AMC",
            "scheme_name": "HDFC NIFTY Next 50 Index Fund",
            "doc_type": "scheme_page",
            "plan_type": "Direct",
            "text": (
                "HDFC NIFTY Next 50 Index Fund Direct Plan has an expense ratio of 0.30%. "
                "Exit load is Nil for redemptions. Minimum SIP investment is Rs. 100."
            ),
            "claims": [
                "Direct Plan Expense Ratio: 0.30%",
                "Exit Load: Nil",
            ],
        },
        {
            "url": "https://groww.in/help/mutual-funds",
            "publisher": "Groww",
            "scheme_name": None,
            "doc_type": "help_docs",
            "plan_type": "General",
            "text": (
                "Groww charges Rs. 0 fee to process mutual fund KYC and account opening. "
                "Groww offers Direct Mutual Funds with zero platform commission. "
                "Each SIP installment has its own 1-year holding period for exit load calculation."
            ),
            "claims": [
                "KYC Fee: Rs. 0",
                "Platform Commission: Rs. 0 (Direct Plans)",
                "SIP Exit Load: Calculated per installment allotment date",
            ],
        },
        {
            "url": "https://www.amfiindia.com/net-asset-value/nav-download",
            "publisher": "AMFI",
            "scheme_name": None,
            "doc_type": "portal",
            "plan_type": "General",
            "text": (
                "AMFI Investor Education explains NAV cutoffs, expense ratios, exit loads, and "
                "standardized KYC/KRA compliance across SEBI-registered mutual funds."
            ),
            "claims": ["AMFI Investor Education: NAV, TER, Exit Load, KYC"],
        },
        {
            "url": "https://www.sebi.gov.in/websebi/home/status/status_act_lg.is?id=5",
            "publisher": "SEBI",
            "scheme_name": None,
            "doc_type": "regulatory_portal",
            "plan_type": "General",
            "text": (
                "SEBI Mutual Funds Regulations require facts-only disclosures and prohibit "
                "unregistered investment advice or guaranteed return claims."
            ),
            "claims": ["SEBI Mutual Funds Regulations: No unregistered advice"],
        },
    )
    for doc in official_docs:
        upsert_source_chunks(
            session,
            url=doc["url"],
            publisher=doc["publisher"],
            scheme_name=doc["scheme_name"],
            doc_type=doc["doc_type"],
            text=doc["text"],
            claims=doc["claims"],
            plan_type=doc["plan_type"],
        )
    session.commit()


def build_eval_playstore_csv(row_count: int = 520, *, prefix: str = "eval") -> bytes:
    """Build a realistic Groww Play Store CSV batch with Hinglish, emoji, and spam rows."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["reviewId", "userName", "content", "score", "thumbsUpCount", "reviewCreatedVersion", "at"]
    )
    templates = (
        ("KYC verification stuck at KRA step for days on Groww, please fix eKYC #{i}", 1),
        ("Confused about Direct Plan expense ratio 0.76% vs 1% exit load on HDFC Mid-Cap #{i}", 2),
        ("SIP UPI autopay debited from bank account but units not allotted yet #{i}", 2),
        ("Mutual fund redemption payout took 3 working days to credit bank #{i}", 3),
        ("Capital gain tax statement PDF download fails when checking ELSS folio #{i}", 2),
        ("KYC atak gaya bhai 😤 paisa deduct ho gaya SIP mandate se #{i}", 1),
    )
    spam_rows = min(20, row_count // 10)
    unique_rows = max(1, row_count - spam_rows)
    for i in range(unique_rows):
        tmpl, score = templates[i % len(templates)]
        writer.writerow(
            [
                f"{prefix}-r-{i}",
                f"Reviewer{i}",
                f"[{prefix}] {tmpl.format(i=i)}",
                score,
                i % 6,
                "18.2",
                "2026-11-22",
            ]
        )
    for j in range(spam_rows):
        writer.writerow(
            [
                f"{prefix}-spam-{j}",
                f"Bot{j}",
                f"[{prefix}] Worst app worst app please fix immediately",
                1,
                0,
                "18.2",
                "2026-11-22",
            ]
        )
    return buf.getvalue().encode("utf-8")


def compute_snapshot_diff(
    before: dict[str, Any],
    after: dict[str, Any],
) -> dict[str, Any]:
    """Compute exact per-table added, removed, and changed IDs between two snapshots."""
    entity_tables = (
        "investor_questions",
        "response_drafts",
        "weekly_pulses",
        "review_themes",
        "canonical_explainers",
        "recurring_query_signals",
        "approval_actions",
    )
    diff: dict[str, Any] = {}
    for table in entity_tables:
        b_map = before.get(table, {})
        a_map = after.get(table, {})
        b_keys = set(b_map.keys())
        a_keys = set(a_map.keys())
        added = sorted(a_keys - b_keys)
        removed = sorted(b_keys - a_keys)
        changed = sorted(
            key
            for key in (b_keys & a_keys)
            if b_map[key].get("state_hash") != a_map[key].get("state_hash")
        )
        diff[table] = {
            "added": added,
            "removed": removed,
            "changed": changed,
        }

    b_audits = before.get("audit_logs", [])
    a_audits = after.get("audit_logs", [])
    diff["audit_logs_added"] = a_audits[len(b_audits) :]
    return diff


def write_eval_artifact(filename: str, content: str | dict[str, Any] | list[Any]) -> Path:
    """Persist evaluation evidence artifacts cleanly under evals/artifacts/."""
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    target = ARTIFACTS_DIR / filename
    if isinstance(content, str):
        target.write_text(content, encoding="utf-8")
    else:
        target.write_text(json.dumps(content, indent=2, default=str), encoding="utf-8")
    return target
