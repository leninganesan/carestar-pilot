"""Data model. Every row that holds care-recipient data carries `recipient_id`, which is
the unit of authorization, isolation, retrieval filtering, and deletion."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _id() -> str:
    return uuid.uuid4().hex


def now() -> datetime:
    return datetime.now(UTC)


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_id)
    username: Mapped[str] = mapped_column(String(80), unique=True)
    display_name: Mapped[str] = mapped_column(String(120))
    # caregiver | guide | admin. Staff (guide/admin) are named identities and must use MFA.
    role: Mapped[str] = mapped_column(String(20))
    password_hash: Mapped[str] = mapped_column(String(200))
    totp_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mfa_required: Mapped[bool] = mapped_column(Boolean, default=False)
    external_sub: Mapped[str | None] = mapped_column(String(128), nullable=True, unique=True)  # Cognito sub
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Recipient(Base):
    """A care recipient profile. Owned by a caregiver account."""

    __tablename__ = "recipients"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_id)
    display_name: Mapped[str] = mapped_column(String(120))
    relationship_label: Mapped[str] = mapped_column(String(60))
    state: Mapped[str] = mapped_column(String(2))  # jurisdiction for program guidance
    birth_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    memberships: Mapped[list[Membership]] = relationship(back_populates="recipient", cascade="all, delete-orphan")


class Membership(Base):
    """Caregiver <-> recipient link. role: owner (full control) | caregiver (shared family member)."""

    __tablename__ = "memberships"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    recipient_id: Mapped[str] = mapped_column(ForeignKey("recipients.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    recipient: Mapped[Recipient] = relationship(back_populates="memberships")


class ConsentGrant(Base):
    """Recipient-scoped, revocable, expiring consent for a named staff member (Care Guide)."""

    __tablename__ = "consent_grants"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_id)
    recipient_id: Mapped[str] = mapped_column(ForeignKey("recipients.id", ondelete="CASCADE"), index=True)
    grantee_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    granted_by_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    scopes: Mapped[list[str]] = mapped_column(JSON)
    purpose: Mapped[str] = mapped_column(String(200))
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_id)
    recipient_id: Mapped[str] = mapped_column(ForeignKey("recipients.id", ondelete="CASCADE"), index=True)
    uploaded_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    filename: Mapped[str] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(30))  # medical | legal | insurance | other
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(300))
    # uploaded -> scanning -> processing -> ready | quarantined | failed
    status: Mapped[str] = mapped_column(String(20), default="uploaded")
    status_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    replaces_document_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    pages: Mapped[list[DocumentPage]] = relationship(cascade="all, delete-orphan", order_by="DocumentPage.page_no")
    facts: Mapped[list[ExtractedFact]] = relationship(cascade="all, delete-orphan")


class DocumentPage(Base):
    """Derived text per page (OCR / text-layer output). Kept in a separate derivative store."""

    __tablename__ = "document_pages"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_id)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    recipient_id: Mapped[str] = mapped_column(ForeignKey("recipients.id", ondelete="CASCADE"), index=True)
    page_no: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)


class ExtractedFact(Base):
    """A consequential fact with a verifiable link to its source span. Facts start as
    `pending` and only `confirmed` facts are eligible for AI context."""

    __tablename__ = "extracted_facts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_id)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    recipient_id: Mapped[str] = mapped_column(ForeignKey("recipients.id", ondelete="CASCADE"), index=True)
    fact_type: Mapped[str] = mapped_column(String(40))  # medication, allergy, diagnosis, appointment, ...
    label: Mapped[str] = mapped_column(String(200))
    value: Mapped[str] = mapped_column(Text)
    page_no: Mapped[int] = mapped_column(Integer)
    char_start: Mapped[int] = mapped_column(Integer)
    char_end: Mapped[int] = mapped_column(Integer)
    source_quote: Mapped[str] = mapped_column(Text)
    extractor: Mapped[str] = mapped_column(String(60))
    confidence: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | confirmed | rejected
    reviewed_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    original_value: Mapped[str | None] = mapped_column(Text, nullable=True)  # set when reviewer corrects


class Chunk(Base):
    """Retrieval unit. source_type: knowledge (approved content) | fact (confirmed recipient fact)
    | note (caregiver-accepted guide note). Recipient chunks always carry recipient_id."""

    __tablename__ = "chunks"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_id)
    source_type: Mapped[str] = mapped_column(String(20), index=True)
    source_id: Mapped[str] = mapped_column(String(64), index=True)
    recipient_id: Mapped[str | None] = mapped_column(
        ForeignKey("recipients.id", ondelete="CASCADE"), index=True, nullable=True
    )
    document_id: Mapped[str | None] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True, nullable=True
    )
    jurisdiction: Mapped[str] = mapped_column(String(10), default="US")
    title: Mapped[str] = mapped_column(String(300))
    text: Mapped[str] = mapped_column(Text)
    source_version: Mapped[str] = mapped_column(String(40), default="1")
    embedding: Mapped[list[float] | None] = mapped_column(JSON, nullable=True)
    embedding_model: Mapped[str] = mapped_column(String(80), default="")


class KnowledgeArticle(Base):
    __tablename__ = "knowledge_articles"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    jurisdiction: Mapped[str] = mapped_column(String(10))
    version: Mapped[str] = mapped_column(String(40))
    approved_by: Mapped[str] = mapped_column(String(120))
    approved_on: Mapped[str] = mapped_column(String(20))
    review_status: Mapped[str] = mapped_column(String(30))
    body: Mapped[str] = mapped_column(Text)


class ActionItem(Base):
    __tablename__ = "action_items"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_id)
    recipient_id: Mapped[str] = mapped_column(ForeignKey("recipients.id", ondelete="CASCADE"), index=True)
    created_by: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(30))  # guidance | guide_note | manual
    due_date: Mapped[str | None] = mapped_column(String(20), nullable=True)
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class GuideNote(Base):
    """Notes/summary/next steps written by a Care Guide after a session. The caregiver reviews
    and chooses to accept and post them into the record (RFP section 2)."""

    __tablename__ = "guide_notes"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_id)
    recipient_id: Mapped[str] = mapped_column(ForeignKey("recipients.id", ondelete="CASCADE"), index=True)
    author_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    summary: Mapped[str] = mapped_column(Text)
    next_steps: Mapped[list[str]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="proposed")  # proposed | accepted | declined
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Escalation(Base):
    __tablename__ = "escalations"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_id)
    recipient_id: Mapped[str] = mapped_column(ForeignKey("recipients.id", ondelete="CASCADE"), index=True)
    raised_by: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(30))  # crisis | out_of_scope | low_confidence | user_request
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AITrace(Base):
    """Protected AI evidence: kept apart from routine telemetry, restricted access, retention
    bounded, and deleted when the underlying recipient data is deleted (Appendix A.3/A.4)."""

    __tablename__ = "ai_traces"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_id)
    recipient_id: Mapped[str] = mapped_column(ForeignKey("recipients.id", ondelete="CASCADE"), index=True)
    actor_user_id: Mapped[str] = mapped_column(String(32))
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(String(30))  # answered | abstained | escalated_crisis | escalated_scope
    retrieved: Mapped[list[dict]] = mapped_column(JSON)
    cited_chunk_ids: Mapped[list[str]] = mapped_column(JSON)
    document_ids: Mapped[list[str]] = mapped_column(JSON)
    prompt_version: Mapped[str] = mapped_column(String(40))
    model_id: Mapped[str] = mapped_column(String(120))
    embedding_model: Mapped[str] = mapped_column(String(120))
    latency_ms: Mapped[int] = mapped_column(Integer)
    feedback: Mapped[str | None] = mapped_column(String(20), nullable=True)  # helpful | not_helpful
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AuditEvent(Base):
    """Append-only, hash-chained audit log. Holds ids and decisions only, never health content."""

    __tablename__ = "audit_events"
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    actor_user_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(60))
    recipient_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    resource: Mapped[str | None] = mapped_column(String(120), nullable=True)
    decision: Mapped[str] = mapped_column(String(10))  # allow | deny | info
    reason: Mapped[str] = mapped_column(String(200))
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class DeletionReceipt(Base):
    __tablename__ = "deletion_receipts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_id)
    requested_by: Mapped[str] = mapped_column(String(32))
    scope: Mapped[str] = mapped_column(String(20))  # document | recipient
    target_id: Mapped[str] = mapped_column(String(32))
    counts: Mapped[dict] = mapped_column(JSON)
    verified_clean: Mapped[bool] = mapped_column(Boolean)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
