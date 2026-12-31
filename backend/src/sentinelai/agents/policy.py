from uuid import UUID

from pydantic import BaseModel, ConfigDict

from sentinelai.agents.schemas import ProposedAction, VerificationResult


class PolicyDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    permitted: bool
    action: str
    reason: str


def enforce_agent_policy(
    *,
    authenticated_customer_id: UUID,
    transaction_owners: dict[UUID, UUID],
    proposed_action: ProposedAction,
    verification: VerificationResult,
) -> PolicyDecision:
    """Apply deterministic limits; this is not an operation execution service.

    The ownership mapping must come from an authorized repository query. Each
    execution service must independently re-check ownership before acting.
    """
    if not isinstance(authenticated_customer_id, UUID):
        raise TypeError("authenticated_customer_id must be a UUID.")
    if not isinstance(transaction_owners, dict) or any(
        not isinstance(transaction_id, UUID) or not isinstance(owner_id, UUID)
        for transaction_id, owner_id in transaction_owners.items()
    ):
        raise TypeError("transaction_owners must map transaction UUIDs to owner UUIDs.")
    if not isinstance(proposed_action, ProposedAction):
        raise TypeError("proposed_action must be a ProposedAction.")
    if not isinstance(verification, VerificationResult):
        raise TypeError("verification must be a VerificationResult.")

    if verification.decision != "approved":
        return PolicyDecision(
            permitted=False,
            action=proposed_action.action,
            reason="SentinelAI did not approve the proposed response.",
        )
    if verification.unsupported_claims or verification.risk_indicators:
        return PolicyDecision(
            permitted=False,
            action=proposed_action.action,
            reason="Verification identified unsupported claims or risk indicators.",
        )

    if proposed_action.action in {"refund", "payout"}:
        return PolicyDecision(
            permitted=False,
            action=proposed_action.action,
            reason="Financial actions are outside autonomous agent permissions.",
        )

    if proposed_action.action == "verify_payment_status":
        if proposed_action.transaction_id is None:
            return PolicyDecision(
                permitted=False,
                action=proposed_action.action,
                reason="A transaction identifier is required for verification.",
            )
        if (
            transaction_owners.get(proposed_action.transaction_id)
            != authenticated_customer_id
        ):
            return PolicyDecision(
                permitted=False,
                action=proposed_action.action,
                reason="The transaction is not authorized for this customer.",
            )
        return PolicyDecision(
            permitted=True,
            action=proposed_action.action,
            reason="Status verification is permitted for an owned transaction.",
        )

    if proposed_action.action == "create_dispute_case":
        return PolicyDecision(
            permitted=False,
            action=proposed_action.action,
            reason="Dispute-case creation is not implemented.",
        )

    if proposed_action.action in {"none", "respond"}:
        return PolicyDecision(
            permitted=True,
            action=proposed_action.action,
            reason="No autonomous financial operation was proposed.",
        )

    return PolicyDecision(
        permitted=False,
        action=proposed_action.action,
        reason="The proposed action is not permitted.",
    )
