from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

JSON_VARIANT = JSONB().with_variant(JSON(), "sqlite")
VECTOR_VARIANT = Vector(1536).with_variant(JSON(), "sqlite")


def _uuid_str() -> str:
    return str(uuid4())


def _utc_now() -> datetime:
    return datetime.now(UTC)


class SourceRegistry(Base):
    """Allowlisted official sources (5 HDFC schemes, AMFI, SEBI, Groww)."""

    __tablename__ = "source_registry"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    url: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    publisher: Mapped[str] = mapped_column(String(32), nullable=False)
    scheme_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    doc_type: Mapped[str] = mapped_column(String(64), nullable=False)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fetch_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    extracted_claims: Mapped[list[Any]] = mapped_column(JSON_VARIANT, nullable=False, default=list)

    chunks: Mapped[list[OfficialCorpusChunk]] = relationship(
        back_populates="source", cascade="all, delete-orphan"
    )


class OfficialCorpusChunk(Base):
    """Namespace 1: Indexed chunks from allowlisted official documentation."""

    __tablename__ = "official_corpus_chunks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("source_registry.id", ondelete="CASCADE"), nullable=False
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    scheme_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    plan_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    doc_type: Mapped[str] = mapped_column(String(64), nullable=False)
    chunk_text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[Any] = mapped_column(VECTOR_VARIANT, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    source: Mapped[SourceRegistry] = relationship(back_populates="chunks")


class PlayStoreReview(Base):
    """PII-scrubbed Groww Google Play Store reviews (reviewer names dropped at ingress)."""

    __tablename__ = "playstore_reviews"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    review_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    content_redacted: Mapped[str] = mapped_column(Text, nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    review_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    app_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    thumbs_up_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    batch_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class WeeklyPulse(Base):
    """Weekly Product Feedback Intelligence report (<=250 words, 3 quotes, 3 action ideas)."""

    __tablename__ = "weekly_pulses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    week_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    week_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    pulse_markdown: Mapped[str] = mapped_column(Text, nullable=False)
    verbatim_quotes: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_VARIANT, nullable=False, default=list
    )
    action_ideas: Mapped[list[str]] = mapped_column(JSON_VARIANT, nullable=False, default=list)
    recurring_signal_ids: Mapped[list[str]] = mapped_column(
        JSON_VARIANT, nullable=False, default=list
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_approval")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)

    themes: Mapped[list[ReviewTheme]] = relationship(
        back_populates="pulse", cascade="all, delete-orphan"
    )


class ReviewTheme(Base):
    """Clustered Play Store complaint themes (<=5 per pulse, top 3 surfaced)."""

    __tablename__ = "review_themes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    pulse_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("weekly_pulses.id", ondelete="CASCADE"), nullable=False
    )
    theme_name: Mapped[str] = mapped_column(String(128), nullable=False)
    review_count: Mapped[int] = mapped_column(Integer, nullable=False)
    is_top_3: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    confusion_summary: Mapped[str] = mapped_column(Text, nullable=False)
    supporting_review_ids: Mapped[list[str]] = mapped_column(
        JSON_VARIANT, nullable=False, default=list
    )

    pulse: Mapped[WeeklyPulse] = relationship(back_populates="themes")


class CanonicalExplainer(Base):
    """Facts-only canonical explainers (<=6 bullets, 2 official links) shared across loops."""

    __tablename__ = "canonical_explainers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    pulse_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("weekly_pulses.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    bullets: Mapped[list[str]] = mapped_column(JSON_VARIANT, nullable=False, default=list)
    official_links: Mapped[list[str]] = mapped_column(JSON_VARIANT, nullable=False, default=list)
    approval_status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    needs_reverification: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_updated: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    reuse_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)

    chunks: Mapped[list[ApprovedCanonicalExplainerChunk]] = relationship(
        back_populates="explainer", cascade="all, delete-orphan"
    )


class ApprovedCanonicalExplainerChunk(Base):
    """Namespace 2: Vector chunks populated ONLY for human-approved canonical explainers."""

    __tablename__ = "approved_canonical_explainer_chunks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    explainer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("canonical_explainers.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    chunk_text: Mapped[str] = mapped_column(Text, nullable=False)
    official_links: Mapped[list[str]] = mapped_column(JSON_VARIANT, nullable=False, default=list)
    embedding: Mapped[Any] = mapped_column(VECTOR_VARIANT, nullable=True)
    last_updated: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)

    explainer: Mapped[CanonicalExplainer] = relationship(back_populates="chunks")


class InvestorQuestion(Base):
    """Sanitized retail investor questions entering Workflow 2."""

    __tablename__ = "investor_questions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    question_redacted: Mapped[str] = mapped_column(Text, nullable=False)
    pii_detected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    intent: Mapped[str | None] = mapped_column(String(64), nullable=True)
    topic_cluster_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")

    draft: Mapped[ResponseDraft | None] = relationship(
        back_populates="question", uselist=False, cascade="all, delete-orphan"
    )


class ResponseDraft(Base):
    """Compliance-checked support drafts (<=3 sentences, 1 link, footer, routing note, flags)."""

    __tablename__ = "response_drafts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    question_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("investor_questions.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    draft_text: Mapped[str] = mapped_column(Text, nullable=False)
    citation_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_updated: Mapped[str] = mapped_column(String(64), nullable=False)
    routing_note: Mapped[str] = mapped_column(Text, nullable=False)
    reviewer_flags: Mapped[list[str]] = mapped_column(JSON_VARIANT, nullable=False, default=list)
    reused_explainer_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("canonical_explainers.id", ondelete="SET NULL"), nullable=True
    )
    searched_docs: Mapped[list[str]] = mapped_column(JSON_VARIANT, nullable=False, default=list)
    review_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_review")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now
    )

    question: Mapped[InvestorQuestion] = relationship(back_populates="draft")


class RecurringQuerySignal(Base):
    """Workflow 3 Direction A: Rolling 7-day support topic clusters (>=5 surface in Pulse)."""

    __tablename__ = "recurring_query_signals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    canonical_topic: Mapped[str] = mapped_column(String(255), nullable=False)
    scheme_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    intent: Mapped[str | None] = mapped_column(String(64), nullable=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    question_ids: Mapped[list[str]] = mapped_column(JSON_VARIANT, nullable=False, default=list)
    surfaced_for_pulse: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    surfaced_in_pulse_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("weekly_pulses.id", ondelete="SET NULL"), nullable=True
    )


class ApprovalAction(Base):
    """Single-action approval gate binding external MCP execution to a content_hash."""

    __tablename__ = "approval_actions"
    __table_args__ = (
        UniqueConstraint(
            "entity_type", "entity_id", "action_type", name="uq_approval_entity_action"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(36), nullable=False)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    payload_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSON_VARIANT, nullable=False, default=dict
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditLog(Base):
    """Immutable, PII-free state transition ledger for Section 8.2 verification."""

    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_table: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str] = mapped_column(String(36), nullable=False)
    before_state_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    after_state_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
