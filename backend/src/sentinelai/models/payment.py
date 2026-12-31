from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from sentinelai.db.base import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('customer', 'administrator')", name="ck_users_role"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(512))
    role: Mapped[str] = mapped_column(String(20), default="customer")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint(
            "customer_id", "idempotency_key", name="uq_transaction_request"
        ),
        UniqueConstraint("id", "customer_id", name="uq_transaction_id_customer"),
        CheckConstraint("amount > 0", name="ck_transaction_positive_amount"),
        CheckConstraint("currency = 'GHS'", name="ck_transaction_currency"),
        CheckConstraint(
            "state IN ('CREATED', 'SUBMITTED', 'PENDING', 'COMPLETED', 'FAILED', "
            "'NEEDS_REVIEW')",
            name="ck_transaction_state",
        ),
        Index("ix_transactions_customer_created", "customer_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("sentinelai.users.id"))
    provider_deposit_id: Mapped[UUID] = mapped_column(Uuid, unique=True, default=uuid4)
    idempotency_key: Mapped[UUID] = mapped_column(Uuid)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 2))
    currency: Mapped[str] = mapped_column(String(3), default="GHS")
    state: Mapped[str] = mapped_column(String(20), default="CREATED")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PaymentEvent(Base):
    __tablename__ = "payment_events"
    __table_args__ = (
        CheckConstraint("source IN ('poll', 'callback')", name="ck_event_source"),
        Index("ix_events_transaction_received", "transaction_id", "received_at"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    transaction_id: Mapped[UUID] = mapped_column(
        ForeignKey("sentinelai.transactions.id")
    )
    event_key: Mapped[str] = mapped_column(String(128), unique=True)
    source: Mapped[str] = mapped_column(String(10))
    provider_status: Mapped[str] = mapped_column(String(64))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Refund(Base):
    __tablename__ = "refunds"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_refund_idempotency_key"),
        CheckConstraint("amount > 0", name="ck_refund_positive_amount"),
        CheckConstraint("currency = 'GHS'", name="ck_refund_currency"),
        CheckConstraint(
            "status IN ('REGISTERED', 'PENDING', 'COMPLETED', 'FAILED', "
            "'NEEDS_REVIEW')",
            name="ck_refund_status",
        ),
        ForeignKeyConstraint(
            ["transaction_id", "customer_id"],
            ["sentinelai.transactions.id", "sentinelai.transactions.customer_id"],
            name="fk_refunds_owned_transaction",
        ),
        Index("ix_refunds_transaction_created", "transaction_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    customer_id: Mapped[UUID] = mapped_column(ForeignKey("sentinelai.users.id"))
    transaction_id: Mapped[UUID] = mapped_column(Uuid)
    provider_refund_id: Mapped[UUID] = mapped_column(Uuid, unique=True, default=uuid4)
    idempotency_key: Mapped[UUID] = mapped_column(Uuid)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 2))
    currency: Mapped[str] = mapped_column(String(3), default="GHS")
    status: Mapped[str] = mapped_column(String(20), default="REGISTERED")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class RefundEvent(Base):
    __tablename__ = "refund_events"
    __table_args__ = (
        Index("ix_refund_events_refund_received", "refund_id", "received_at"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    refund_id: Mapped[UUID] = mapped_column(ForeignKey("sentinelai.refunds.id"))
    callback_digest: Mapped[str] = mapped_column(String(64), unique=True)
    provider_status: Mapped[str] = mapped_column(String(64))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class RateLimitBucket(Base):
    __tablename__ = "rate_limit_buckets"
    __table_args__ = (
        CheckConstraint("request_count > 0", name="ck_rate_limit_positive_count"),
    )
    bucket_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    request_count: Mapped[int] = mapped_column()
