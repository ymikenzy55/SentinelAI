"""Persist disputes, conversations, agent runs, and verification/audit records.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

SCHEMA = "sentinelai"


def upgrade():
    op.create_unique_constraint(
        "uq_transaction_id_customer",
        "transactions",
        ["id", "customer_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "disputes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("transaction_id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.Column("category", sa.String(40), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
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
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["sentinelai.users.id"],
            name="fk_disputes_customer_id_users",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_id", "customer_id"],
            ["sentinelai.transactions.id", "sentinelai.transactions.customer_id"],
            name="fk_disputes_owned_transaction",
        ),
        sa.UniqueConstraint(
            "customer_id", "idempotency_key", name="uq_dispute_request"
        ),
        sa.CheckConstraint(
            "category IN ('payment_missing', 'duplicate_payment', "
            "'incorrect_amount', 'other')",
            name="ck_disputes_category",
        ),
        sa.CheckConstraint(
            "state IN ('OPEN', 'UNDER_REVIEW', 'RESOLVED', 'CLOSED', 'NEEDS_REVIEW')",
            name="ck_disputes_state",
        ),
        sa.CheckConstraint(
            "char_length(description) BETWEEN 1 AND 4000",
            name="ck_disputes_description_length",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_disputes_customer_created",
        "disputes",
        ["customer_id", "created_at"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_disputes_transaction",
        "disputes",
        ["transaction_id"],
        schema=SCHEMA,
    )
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(10), nullable=False),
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
            name="fk_conversations_customer_id_users",
        ),
        sa.CheckConstraint(
            "state IN ('ACTIVE', 'CLOSED')",
            name="ck_conversations_state",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_conversations_customer_updated",
        "conversations",
        ["customer_id", "updated_at"],
        schema=SCHEMA,
    )
    op.create_table(
        "messages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["sentinelai.conversations.id"],
            name="fk_messages_conversation_id_conversations",
        ),
        sa.UniqueConstraint(
            "conversation_id", "sequence_number", name="uq_messages_sequence"
        ),
        sa.CheckConstraint(
            "sequence_number > 0",
            name="ck_messages_positive_sequence",
        ),
        sa.CheckConstraint(
            "role IN ('customer', 'assistant', 'verifier')",
            name="ck_messages_role",
        ),
        sa.CheckConstraint(
            "char_length(content) BETWEEN 1 AND 8000",
            name="ck_messages_content_length",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_messages_conversation_created",
        "messages",
        ["conversation_id", "created_at"],
        schema=SCHEMA,
    )
    op.create_table(
        "agent_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("model_name", sa.String(128), nullable=False),
        sa.Column("correction_count", sa.Integer(), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["sentinelai.conversations.id"],
            name="fk_agent_runs_conversation_id_conversations",
        ),
        sa.CheckConstraint(
            "status IN ('RUNNING', 'COMPLETED', 'FAILED', 'NEEDS_CORRECTION')",
            name="ck_agent_runs_status",
        ),
        sa.CheckConstraint(
            "correction_count >= 0",
            name="ck_agent_runs_corrections",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_agent_runs_conversation_started",
        "agent_runs",
        ["conversation_id", "started_at"],
        schema=SCHEMA,
    )
    op.create_table(
        "verification_logs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("agent_run_id", sa.Uuid(), nullable=False),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("reason", sa.String(4000), nullable=False),
        sa.Column("feedback", sa.JSON(), nullable=False),
        sa.Column("unsupported_claims", sa.JSON(), nullable=False),
        sa.Column("risk_indicators", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["agent_run_id"],
            ["sentinelai.agent_runs.id"],
            name="fk_verification_logs_agent_run_id_agent_runs",
        ),
        sa.CheckConstraint(
            "decision IN ('approved', 'needs_correction', 'rejected')",
            name="ck_verification_logs_decision",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_verification_logs_run_created",
        "verification_logs",
        ["agent_run_id", "created_at"],
        schema=SCHEMA,
    )
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("agent_run_id", sa.Uuid(), nullable=True),
        sa.Column("actor_type", sa.String(16), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("resource_type", sa.String(32), nullable=False),
        sa.Column("resource_id", sa.Uuid(), nullable=True),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["agent_run_id"],
            ["sentinelai.agent_runs.id"],
            name="fk_audit_logs_agent_run_id_agent_runs",
        ),
        sa.CheckConstraint(
            "actor_type IN ('customer', 'administrator', 'agent', 'system')",
            name="ck_audit_logs_actor_type",
        ),
        sa.CheckConstraint(
            "outcome IN ('allowed', 'denied', 'recorded')",
            name="ck_audit_logs_outcome",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_audit_logs_run_created",
        "audit_logs",
        ["agent_run_id", "created_at"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_audit_logs_resource",
        "audit_logs",
        ["resource_type", "resource_id"],
        schema=SCHEMA,
    )


def downgrade():
    op.drop_table("audit_logs", schema=SCHEMA)
    op.drop_table("verification_logs", schema=SCHEMA)
    op.drop_table("agent_runs", schema=SCHEMA)
    op.drop_table("messages", schema=SCHEMA)
    op.drop_table("conversations", schema=SCHEMA)
    op.drop_table("disputes", schema=SCHEMA)
    op.drop_constraint(
        "uq_transaction_id_customer",
        "transactions",
        schema=SCHEMA,
        type_="unique",
    )
