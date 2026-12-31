from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from sentinelai.db.base import Base


class Dispute(Base):
    __tablename__ = "disputes"
    __table_args__ = (
        UniqueConstraint("customer_id", "idempotency_key", name="uq_dispute_request"),
        ForeignKeyConstraint(
            ["transaction_id", "customer_id"],
            ["sentinelai.transactions.id", "sentinelai.transactions.customer_id"],
            name="fk_disputes_owned_transaction",
        ),
        CheckConstraint(
            "category IN ('payment_missing', 'duplicate_payment', "
            "'incorrect_amount', 'other')",
            name="ck_disputes_category",
        ),
        CheckConstraint(
            "state IN ('OPEN', 'UNDER_REVIEW', 'RESOLVED', 'CLOSED', 'NEEDS_REVIEW')",
            name="ck_disputes_state",
        ),
        CheckConstraint(
            "char_length(description) BETWEEN 1 AND 4000",
            name="ck_disputes_description_length",
        ),
        Index("ix_disputes_customer_created", "customer_id", "created_at"),
        Index("ix_disputes_transaction", "transaction_id"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("sentinelai.users.id"))
    transaction_id: Mapped[UUID] = mapped_column(Uuid)
    idempotency_key: Mapped[UUID] = mapped_column(Uuid)
    category: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(20), default="OPEN")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint("state IN ('ACTIVE', 'CLOSED')", name="ck_conversations_state"),
        Index("ix_conversations_customer_updated", "customer_id", "updated_at"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("sentinelai.users.id"))
    state: Mapped[str] = mapped_column(String(10), default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint(
            "conversation_id", "sequence_number", name="uq_messages_sequence"
        ),
        CheckConstraint("sequence_number > 0", name="ck_messages_positive_sequence"),
        CheckConstraint(
            "role IN ('customer', 'assistant', 'verifier')",
            name="ck_messages_role",
        ),
        CheckConstraint(
            "char_length(content) BETWEEN 1 AND 8000",
            name="ck_messages_content_length",
        ),
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("sentinelai.conversations.id")
    )
    sequence_number: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AgentRun(Base):
    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('RUNNING', 'COMPLETED', 'FAILED', 'NEEDS_CORRECTION')",
            name="ck_agent_runs_status",
        ),
        CheckConstraint("correction_count >= 0", name="ck_agent_runs_corrections"),
        Index("ix_agent_runs_conversation_started", "conversation_id", "started_at"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("sentinelai.conversations.id")
    )
    status: Mapped[str] = mapped_column(String(20), default="RUNNING")
    model_name: Mapped[str] = mapped_column(String(128))
    correction_count: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))


class VerificationLog(Base):
    __tablename__ = "verification_logs"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('approved', 'needs_correction', 'rejected')",
            name="ck_verification_logs_decision",
        ),
        Index("ix_verification_logs_run_created", "agent_run_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    agent_run_id: Mapped[UUID] = mapped_column(ForeignKey("sentinelai.agent_runs.id"))
    decision: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(String(4000))
    feedback: Mapped[list[str]] = mapped_column(JSON)
    unsupported_claims: Mapped[list[str]] = mapped_column(JSON)
    risk_indicators: Mapped[list[str]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        CheckConstraint(
            "actor_type IN ('customer', 'administrator', 'agent', 'system')",
            name="ck_audit_logs_actor_type",
        ),
        CheckConstraint(
            "outcome IN ('allowed', 'denied', 'recorded')",
            name="ck_audit_logs_outcome",
        ),
        Index("ix_audit_logs_run_created", "agent_run_id", "created_at"),
        Index("ix_audit_logs_resource", "resource_type", "resource_id"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    agent_run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("sentinelai.agent_runs.id")
    )
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[UUID | None] = mapped_column(Uuid)
    action: Mapped[str] = mapped_column(String(64))
    resource_type: Mapped[str] = mapped_column(String(32))
    resource_id: Mapped[UUID | None] = mapped_column(Uuid)
    outcome: Mapped[str] = mapped_column(String(16))
    details: Mapped[dict[str, str]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
