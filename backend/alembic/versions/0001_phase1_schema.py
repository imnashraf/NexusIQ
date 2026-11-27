"""Phase 1 schema: 10 relational tables + 2 isolated vector chunk namespaces.

Revision ID: 0001_phase1_schema
Revises:
Create Date: 2026-11-22
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.models import JSON_VARIANT, VECTOR_VARIANT

revision: str = "0001_phase1_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_postgres = bind.dialect.name == "postgresql"

    if is_postgres:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
        op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")

    op.create_table(
        "source_registry",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("url", sa.Text(), nullable=False, unique=True),
        sa.Column("publisher", sa.String(length=32), nullable=False),
        sa.Column("scheme_name", sa.String(length=255), nullable=True),
        sa.Column("doc_type", sa.String(length=64), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column("fetch_status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("extracted_claims", JSON_VARIANT, nullable=False),
    )

    op.create_table(
        "official_corpus_chunks",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "source_id",
            sa.String(length=36),
            sa.ForeignKey("source_registry.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("scheme_name", sa.String(length=255), nullable=True),
        sa.Column("plan_type", sa.String(length=32), nullable=True),
        sa.Column("doc_type", sa.String(length=64), nullable=False),
        sa.Column("chunk_text", sa.Text(), nullable=False),
        sa.Column("embedding", VECTOR_VARIANT, nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
    )

    op.create_table(
        "playstore_reviews",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("review_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("content_redacted", sa.Text(), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("review_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("app_version", sa.String(length=64), nullable=True),
        sa.Column("thumbs_up_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("batch_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "weekly_pulses",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("week_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("week_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("pulse_markdown", sa.Text(), nullable=False),
        sa.Column("verbatim_quotes", JSON_VARIANT, nullable=False),
        sa.Column("action_ideas", JSON_VARIANT, nullable=False),
        sa.Column("recurring_signal_ids", JSON_VARIANT, nullable=False),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default="pending_approval"
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "review_themes",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "pulse_id",
            sa.String(length=36),
            sa.ForeignKey("weekly_pulses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("theme_name", sa.String(length=128), nullable=False),
        sa.Column("review_count", sa.Integer(), nullable=False),
        sa.Column("is_top_3", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("confusion_summary", sa.Text(), nullable=False),
        sa.Column("supporting_review_ids", JSON_VARIANT, nullable=False),
    )

    op.create_table(
        "canonical_explainers",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "pulse_id",
            sa.String(length=36),
            sa.ForeignKey("weekly_pulses.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("bullets", JSON_VARIANT, nullable=False),
        sa.Column("official_links", JSON_VARIANT, nullable=False),
        sa.Column("approval_status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("needs_reverification", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("last_updated", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reuse_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by", sa.String(length=128), nullable=True),
    )

    op.create_table(
        "approved_canonical_explainer_chunks",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "explainer_id",
            sa.String(length=36),
            sa.ForeignKey("canonical_explainers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("chunk_text", sa.Text(), nullable=False),
        sa.Column("official_links", JSON_VARIANT, nullable=False),
        sa.Column("embedding", VECTOR_VARIANT, nullable=True),
        sa.Column("last_updated", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "investor_questions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("question_redacted", sa.Text(), nullable=False),
        sa.Column("pii_detected", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("intent", sa.String(length=64), nullable=True),
        sa.Column("topic_cluster_id", sa.String(length=36), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
    )

    op.create_table(
        "response_drafts",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "question_id",
            sa.String(length=36),
            sa.ForeignKey("investor_questions.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("draft_text", sa.Text(), nullable=False),
        sa.Column("citation_url", sa.Text(), nullable=True),
        sa.Column("last_updated", sa.String(length=64), nullable=False),
        sa.Column("routing_note", sa.Text(), nullable=False),
        sa.Column("reviewer_flags", JSON_VARIANT, nullable=False),
        sa.Column(
            "reused_explainer_id",
            sa.String(length=36),
            sa.ForeignKey("canonical_explainers.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("searched_docs", JSON_VARIANT, nullable=False),
        sa.Column(
            "review_status", sa.String(length=32), nullable=False, server_default="pending_review"
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "recurring_query_signals",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("canonical_topic", sa.String(length=255), nullable=False),
        sa.Column("scheme_name", sa.String(length=255), nullable=True),
        sa.Column("intent", sa.String(length=64), nullable=True),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("occurrence_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("question_ids", JSON_VARIANT, nullable=False),
        sa.Column("surfaced_for_pulse", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "surfaced_in_pulse_id",
            sa.String(length=36),
            sa.ForeignKey("weekly_pulses.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )

    op.create_table(
        "approval_actions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.String(length=36), nullable=False),
        sa.Column("action_type", sa.String(length=64), nullable=False),
        sa.Column("target_ref", sa.String(length=255), nullable=False),
        sa.Column("payload_snapshot", JSON_VARIANT, nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "entity_type", "entity_id", "action_type", name="uq_approval_entity_action"
        ),
    )

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("actor", sa.String(length=128), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("target_table", sa.String(length=64), nullable=False),
        sa.Column("target_id", sa.String(length=36), nullable=False),
        sa.Column("before_state_hash", sa.String(length=64), nullable=True),
        sa.Column("after_state_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    if is_postgres:
        # Hybrid full-text + vector cosine indexes for Supabase PostgreSQL + pgvector
        op.execute(
            "CREATE INDEX ix_official_chunks_fts ON official_corpus_chunks "
            "USING GIN (to_tsvector('english', chunk_text))"
        )
        op.execute(
            "CREATE INDEX ix_explainer_chunks_fts ON approved_canonical_explainer_chunks "
            "USING GIN (to_tsvector('english', chunk_text))"
        )
        op.execute(
            "CREATE INDEX ix_official_chunks_vec ON official_corpus_chunks "
            "USING hnsw (embedding vector_cosine_ops)"
        )
        op.execute(
            "CREATE INDEX ix_explainer_chunks_vec ON approved_canonical_explainer_chunks "
            "USING hnsw (embedding vector_cosine_ops)"
        )


def downgrade() -> None:
    for table_name in (
        "audit_logs",
        "approval_actions",
        "recurring_query_signals",
        "response_drafts",
        "investor_questions",
        "approved_canonical_explainer_chunks",
        "canonical_explainers",
        "review_themes",
        "weekly_pulses",
        "playstore_reviews",
        "official_corpus_chunks",
        "source_registry",
    ):
        op.drop_table(table_name)
