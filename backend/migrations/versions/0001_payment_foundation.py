"""Users, transactions and payment events.

Revision ID: 0001
Revises: none
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("email", sa.String(254), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(512), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "role IN ('customer', 'administrator')", name="ck_users_role"
        ),
        schema="sentinelai",
    )
    op.create_table(
        "transactions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "customer_id",
            sa.Uuid(),
            sa.ForeignKey("sentinelai.users.id"),
            nullable=False,
        ),
        sa.Column("provider_deposit_id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.Numeric(20, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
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
        sa.UniqueConstraint(
            "customer_id", "idempotency_key", name="uq_transaction_request"
        ),
        sa.CheckConstraint("amount > 0", name="ck_transaction_positive_amount"),
        sa.CheckConstraint("currency = 'GHS'", name="ck_transaction_currency"),
        sa.CheckConstraint(
            "state IN ('CREATED', 'SUBMITTED', 'PENDING', 'COMPLETED', "
            "'FAILED', 'NEEDS_REVIEW')",
            name="ck_transaction_state",
        ),
        schema="sentinelai",
    )
    op.create_index(
        "ix_transactions_customer_created",
        "transactions",
        ["customer_id", "created_at"],
        schema="sentinelai",
    )
    op.create_table(
        "payment_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "transaction_id",
            sa.Uuid(),
            sa.ForeignKey("sentinelai.transactions.id"),
            nullable=False,
        ),
        sa.Column("event_key", sa.String(128), nullable=False, unique=True),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("provider_status", sa.String(64), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("source IN ('poll', 'callback')", name="ck_event_source"),
        schema="sentinelai",
    )
    op.create_index(
        "ix_events_transaction_received",
        "payment_events",
        ["transaction_id", "received_at"],
        schema="sentinelai",
    )


def downgrade():
    op.drop_table("payment_events", schema="sentinelai")
    op.drop_table("transactions", schema="sentinelai")
    op.drop_table("users", schema="sentinelai")
