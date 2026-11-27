from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine, inspect

from alembic import command
from app.db.models import (
    ApprovalAction,
    AuditLog,
    CanonicalExplainer,
    InvestorQuestion,
    ResponseDraft,
    SourceRegistry,
)
from app.db.session import get_session_factory

EXPECTED_TABLES = {
    "source_registry",
    "official_corpus_chunks",
    "playstore_reviews",
    "weekly_pulses",
    "review_themes",
    "canonical_explainers",
    "approved_canonical_explainer_chunks",
    "investor_questions",
    "response_drafts",
    "recurring_query_signals",
    "approval_actions",
    "audit_logs",
}


def test_alembic_migration_creates_all_phase1_tables_and_supports_crud(tmp_path: Path) -> None:
    db_file = tmp_path / "phase1_test.db"
    db_url = f"sqlite:///{db_file}"

    backend_dir = Path(__file__).resolve().parents[2] / "backend"
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(alembic_cfg, "head")

    engine = create_engine(db_url)
    tables = set(inspect(engine).get_table_names())
    assert EXPECTED_TABLES.issubset(tables)

    session_factory = get_session_factory(db_url)
    with session_factory() as session:
        source = SourceRegistry(
            url="https://www.hdfcfund.com/",
            publisher="AMC",
            scheme_name="HDFC Flexi Cap Fund",
            doc_type="scheme_page",
            fetch_status="ok",
            last_checked_at=datetime.now(UTC),
            extracted_claims=["Direct plan TER published by AMC."],
        )
        explainer = CanonicalExplainer(
            title="SIP Exit Load Explained",
            bullets=["Each SIP installment has an independent holding period."],
            official_links=["https://www.hdfcfund.com/", "https://groww.in/help/mutual-funds"],
            approval_status="draft",
        )
        question = InvestorQuestion(
            question_redacted="What is the exit load on HDFC Flexi Cap?",
            pii_detected=False,
            intent="exit_load",
        )
        session.add_all([source, explainer, question])
        session.flush()

        draft = ResponseDraft(
            question_id=question.id,
            draft_text="Exit load details are published in the official SID.",
            citation_url=source.url,
            last_updated="2026-11-22",
            routing_note="facts_only_hdfc_scheme",
            reviewer_flags=[],
            reused_explainer_id=explainer.id,
            searched_docs=[source.url],
        )
        action = ApprovalAction(
            entity_type="explainer",
            entity_id=explainer.id,
            action_type="google_doc_append",
            target_ref="doc-123",
            payload_snapshot={"title": explainer.title},
            content_hash="abc123",
        )
        session.add_all([draft, action])
        session.flush()
        audit = AuditLog(
            actor="system_test",
            event_type="draft_created",
            target_table="response_drafts",
            target_id=draft.id,
            before_state_hash=None,
            after_state_hash="def456",
        )
        session.add(audit)
        session.commit()

        assert session.get(ResponseDraft, draft.id) is not None
        assert session.get(ApprovalAction, action.id) is not None
