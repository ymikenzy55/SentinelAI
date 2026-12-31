from typing import Literal, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from sqlalchemy.exc import SQLAlchemyError

from sentinelai.agents.groq import GroqAgentError
from sentinelai.agents.policy import PolicyDecision, enforce_agent_policy
from sentinelai.agents.schemas import (
    CustomerSupportRequest,
    CustomerSupportResult,
    VerificationResult,
)
from sentinelai.agents.support import CustomerSupportAgent
from sentinelai.agents.tools import (
    AgentToolError,
    PaymentInvestigationTools,
    TransactionToolInput,
    UnauthorizedTransactionAccess,
)
from sentinelai.agents.verification import SentinelAIVerifier

WorkflowErrorCode = Literal[
    "support_unavailable",
    "support_tool_failed",
    "verification_unavailable",
    "verification_tool_failed",
    "database_unavailable",
]


class SentinelWorkflowState(TypedDict, total=False):
    request: CustomerSupportRequest
    support_result: CustomerSupportResult
    verification_result: VerificationResult
    policy_decision: PolicyDecision
    correction_count: int
    error_code: WorkflowErrorCode


def build_support_workflow(
    *,
    customer_id: UUID,
    support_agent: CustomerSupportAgent,
    verifier: SentinelAIVerifier,
    tools: PaymentInvestigationTools,
    max_corrections: int = 1,
):
    if not isinstance(customer_id, UUID):
        raise TypeError("customer_id must be a UUID.")
    if not isinstance(support_agent, CustomerSupportAgent):
        raise TypeError("support_agent must be a CustomerSupportAgent.")
    if not isinstance(verifier, SentinelAIVerifier):
        raise TypeError("verifier must be a SentinelAIVerifier.")
    if not isinstance(tools, PaymentInvestigationTools):
        raise TypeError("tools must be PaymentInvestigationTools.")
    if not isinstance(max_corrections, int) or isinstance(max_corrections, bool):
        raise TypeError("max_corrections must be an integer.")
    if not 0 <= max_corrections <= 2:
        raise ValueError("max_corrections must be between zero and two.")

    async def support_node(state: SentinelWorkflowState) -> dict:
        try:
            result = await support_agent.respond_with_tools(state["request"], tools)
        except GroqAgentError:
            return {"error_code": "support_unavailable"}
        except AgentToolError:
            return {"error_code": "support_tool_failed"}
        except SQLAlchemyError:
            return {"error_code": "database_unavailable"}
        return {"support_result": result}

    async def verification_node(state: SentinelWorkflowState) -> dict:
        try:
            result = await verifier.verify(
                customer_message=state["request"].customer_message,
                original_evidence=state["request"].evidence,
                support_result=state["support_result"],
                tools=tools,
            )
        except GroqAgentError:
            return {"error_code": "verification_unavailable"}
        except AgentToolError:
            return {"error_code": "verification_tool_failed"}
        except SQLAlchemyError:
            return {"error_code": "database_unavailable"}
        return {"verification_result": result}

    async def policy_node(state: SentinelWorkflowState) -> dict:
        proposed_action = state["support_result"].proposed_action
        transaction_owners: dict[UUID, UUID] = {}
        if (
            proposed_action.action == "verify_payment_status"
            and proposed_action.transaction_id is not None
        ):
            try:
                await tools.get_transaction_details(
                    TransactionToolInput(transaction_id=proposed_action.transaction_id)
                )
            except UnauthorizedTransactionAccess:
                pass
            except AgentToolError:
                return {"error_code": "verification_tool_failed"}
            except SQLAlchemyError:
                return {"error_code": "database_unavailable"}
            else:
                transaction_owners[proposed_action.transaction_id] = customer_id

        decision = enforce_agent_policy(
            authenticated_customer_id=customer_id,
            transaction_owners=transaction_owners,
            proposed_action=proposed_action,
            verification=state["verification_result"],
        )
        return {"policy_decision": decision}

    def route_after_policy(state: SentinelWorkflowState) -> str:
        if state.get("error_code") or state["policy_decision"].permitted:
            return END
        if state.get("correction_count", 0) >= max_corrections:
            return END
        return "prepare_correction"

    def prepare_correction(state: SentinelWorkflowState) -> dict:
        verification = state["verification_result"]
        feedback = [
            *verification.feedback,
            *(f"Unsupported claim: {item}" for item in verification.unsupported_claims),
            *(f"Risk indicator: {item}" for item in verification.risk_indicators),
            state["policy_decision"].reason,
        ]
        if not any(item.strip() for item in feedback):
            feedback = ["Revise the response to satisfy the verification checks."]
        request = state["request"].model_copy(
            update={"revision_feedback": feedback[:20]}
        )
        return {
            "request": request,
            "correction_count": state.get("correction_count", 0) + 1,
        }

    builder = StateGraph(SentinelWorkflowState)
    builder.add_node("support", support_node)
    builder.add_node("verification", verification_node)
    builder.add_node("policy", policy_node)
    builder.add_node("prepare_correction", prepare_correction)
    builder.add_edge(START, "support")
    builder.add_conditional_edges(
        "support",
        lambda state: END if state.get("error_code") else "verification",
    )
    builder.add_conditional_edges(
        "verification",
        lambda state: END if state.get("error_code") else "policy",
    )
    builder.add_conditional_edges("policy", route_after_policy)
    builder.add_edge("prepare_correction", "support")
    return builder.compile()
