from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from sentinelai.agents.schemas import VerificationResult
from sentinelai.models import (
    AgentRun,
    AuditLog,
    Conversation,
    Dispute,
    Message,
    VerificationLog,
)
from sentinelai.models.payment import Transaction

DISPUTE_CATEGORIES = {
    "payment_missing",
    "duplicate_payment",
    "incorrect_amount",
    "other",
}
MESSAGE_ROLES = {"customer", "assistant", "verifier"}
AUDIT_ACTOR_TYPES = {"customer", "administrator", "agent", "system"}
AUDIT_OUTCOMES = {"allowed", "denied", "recorded"}


async def create_dispute(
    session: AsyncSession,
    *,
    customer_id: UUID,
    transaction_id: UUID,
    idempotency_key: UUID,
    category: str,
    description: str,
) -> Dispute | None:
    if category not in DISPUTE_CATEGORIES:
        raise ValueError("Unsupported dispute category.")
    if not isinstance(description, str) or not description.strip():
        raise ValueError("Dispute description must not be empty.")
    if len(description) > 4000:
        raise ValueError("Dispute description is too long.")

    transaction = await session.scalar(
        select(Transaction.id).where(
            Transaction.id == transaction_id,
            Transaction.customer_id == customer_id,
        )
    )
    if transaction is None:
        return None

    existing = await session.scalar(
        select(Dispute).where(
            Dispute.customer_id == customer_id,
            Dispute.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        return existing

    dispute = Dispute(
        customer_id=customer_id,
        transaction_id=transaction_id,
        idempotency_key=idempotency_key,
        category=category,
        description=description,
    )
    session.add(dispute)
    await session.flush()
    return dispute


async def create_conversation(
    session: AsyncSession,
    *,
    customer_id: UUID,
) -> Conversation:
    conversation = Conversation(customer_id=customer_id)
    session.add(conversation)
    await session.flush()
    return conversation


async def close_conversation(
    session: AsyncSession,
    *,
    customer_id: UUID,
    conversation_id: UUID,
) -> Conversation | None:
    conversation = await session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.customer_id == customer_id,
            Conversation.state == "ACTIVE",
        )
    )
    if conversation is None:
        return None
    conversation.state = "CLOSED"
    await session.flush()
    return conversation


async def append_message(
    session: AsyncSession,
    *,
    customer_id: UUID,
    conversation_id: UUID,
    sequence_number: int,
    role: str,
    content: str,
) -> Message | None:
    if not isinstance(sequence_number, int) or isinstance(sequence_number, bool):
        raise TypeError("sequence_number must be an integer.")
    if sequence_number < 1:
        raise ValueError("sequence_number must be positive.")
    if role not in MESSAGE_ROLES:
        raise ValueError("Unsupported conversation message role.")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Message content must not be empty.")
    if len(content) > 8000:
        raise ValueError("Message content is too long.")

    conversation = await session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.customer_id == customer_id,
            Conversation.state == "ACTIVE",
        )
    )
    if conversation is None:
        return None

    message = Message(
        conversation_id=conversation_id,
        sequence_number=sequence_number,
        role=role,
        content=content,
    )
    conversation.updated_at = func.now()
    session.add(message)
    await session.flush()
    return message


async def create_agent_run(
    session: AsyncSession,
    *,
    customer_id: UUID,
    conversation_id: UUID,
    model_name: str,
) -> AgentRun | None:
    if not isinstance(model_name, str) or not model_name.strip():
        raise ValueError("model_name must not be empty.")
    if len(model_name) > 128:
        raise ValueError("model_name is too long.")
    conversation = await session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.customer_id == customer_id,
            Conversation.state == "ACTIVE",
        )
    )
    if conversation is None:
        return None

    run = AgentRun(conversation_id=conversation_id, model_name=model_name)
    session.add(run)
    await session.flush()
    return run


async def finish_agent_run(
    session: AsyncSession,
    *,
    customer_id: UUID,
    agent_run_id: UUID,
    status: str,
    error_code: str | None = None,
) -> AgentRun | None:
    if status not in {"COMPLETED", "FAILED", "NEEDS_CORRECTION"}:
        raise ValueError("Invalid final agent-run status.")
    if error_code is not None and (
        not error_code
        or len(error_code) > 64
        or not error_code.isascii()
        or not error_code.islower()
        or not error_code.replace("_", "").isalnum()
    ):
        raise ValueError("error_code must be a safe short code.")
    run = await session.scalar(
        select(AgentRun)
        .join(Conversation, Conversation.id == AgentRun.conversation_id)
        .where(
            AgentRun.id == agent_run_id,
            Conversation.customer_id == customer_id,
            AgentRun.status == "RUNNING",
        )
    )
    if run is None:
        return None
    run.status = status
    run.error_code = error_code
    run.completed_at = func.now()
    await session.flush()
    return run


async def record_verification(
    session: AsyncSession,
    *,
    customer_id: UUID,
    agent_run_id: UUID,
    result: VerificationResult,
) -> VerificationLog | None:
    if not isinstance(result, VerificationResult):
        raise TypeError("result must be a VerificationResult.")
    run = await session.scalar(
        select(AgentRun)
        .join(Conversation, Conversation.id == AgentRun.conversation_id)
        .where(
            AgentRun.id == agent_run_id,
            Conversation.customer_id == customer_id,
        )
    )
    if run is None:
        return None

    log = VerificationLog(
        agent_run_id=agent_run_id,
        decision=result.decision,
        reason=result.reason,
        feedback=result.feedback,
        unsupported_claims=result.unsupported_claims,
        risk_indicators=result.risk_indicators,
    )
    session.add(log)
    await session.flush()
    return log


async def record_audit_event(
    session: AsyncSession,
    *,
    agent_run_id: UUID | None,
    actor_type: str,
    actor_id: UUID | None,
    action: str,
    resource_type: str,
    resource_id: UUID | None,
    outcome: str,
    details: dict[str, str],
) -> AuditLog:
    if actor_type not in AUDIT_ACTOR_TYPES:
        raise ValueError("Unsupported audit actor type.")
    if outcome not in AUDIT_OUTCOMES:
        raise ValueError("Unsupported audit outcome.")
    if not action or len(action) > 64:
        raise ValueError("Invalid audit action.")
    if not resource_type or len(resource_type) > 32:
        raise ValueError("Invalid audit resource type.")
    if not isinstance(details, dict) or any(
        not isinstance(key, str) or not isinstance(value, str)
        for key, value in details.items()
    ):
        raise TypeError("Audit details must be a string-to-string mapping.")

    log = AuditLog(
        agent_run_id=agent_run_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        outcome=outcome,
        details=details,
    )
    session.add(log)
    await session.flush()
    return log
