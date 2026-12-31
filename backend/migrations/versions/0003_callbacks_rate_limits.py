"""Persist refund tracking, callback events, and shared rate-limit buckets.

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

SCHEMA = "sentinelai"


def upgrade():
    op.create_table(
        "refunds",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("transaction_id", sa.Uuid(), nullable=False),
        sa.Column("provider_refund_id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.Numeric(20, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["sentinelai.users.id"],
            name="fk_refunds_customer_id_users",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_id", "customer_id"],
            ["sentinelai.transactions.id", "sentinelai.transactions.customer_id"],
            name="fk_refunds_owned_transaction",
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_refund_idempotency_key"),
        sa.CheckConstraint("amount > 0", name="ck_refund_positive_amount"),
        sa.CheckConstraint("currency = 'GHS'", name="ck_refund_currency"),
        sa.CheckConstraint(
            "status IN ('REGISTERED', 'PENDING', 'COMPLETED', 'FAILED', "
            "'NEEDS_REVIEW')",
            name="ck_refund_status",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_refunds_transaction_created",
        "refunds",
        ["transaction_id", "created_at"],
        schema=SCHEMA,
    )
    op.create_table(
        "refund_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("refund_id", sa.Uuid(), nullable=False),
        sa.Column("callback_digest", sa.String(64), nullable=False, unique=True),
        sa.Column("provider_status", sa.String(64), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["refund_id"],
            ["sentinelai.refunds.id"],
            name="fk_refund_events_refund_id_refunds",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_refund_events_refund_received",
        "refund_events",
        ["refund_id", "received_at"],
        schema=SCHEMA,
    )
    op.create_table(
        "rate_limit_buckets",
        sa.Column("bucket_key", sa.String(64), primary_key=True),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("request_count", sa.Integer(), nullable=False),
        sa.CheckConstraint("request_count > 0", name="ck_rate_limit_positive_count"),
        schema=SCHEMA,
    )


def downgrade():
    op.drop_table("rate_limit_buckets", schema=SCHEMA)
    op.drop_table("refund_events", schema=SCHEMA)
    op.drop_index("ix_refunds_transaction_created", table_name="refunds", schema=SCHEMA)
    op.drop_table("refunds", schema=SCHEMA)
