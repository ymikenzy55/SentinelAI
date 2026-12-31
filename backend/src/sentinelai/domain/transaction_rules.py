"""Initial GHS payment validation; no provider limits or outcomes are inferred."""

from decimal import Decimal

INTERNAL_TRANSACTION_STATES = frozenset(
    {"CREATED", "SUBMITTED", "PENDING", "COMPLETED", "FAILED", "NEEDS_REVIEW"}
)

TERMINAL_TRANSACTION_STATES = frozenset({"COMPLETED", "FAILED"})


def map_provider_status_to_internal_state(provider_status: str) -> str:
    """Map provider outcomes without interpreting unknown statuses as success."""
    if not isinstance(provider_status, str):
        raise TypeError("Provider status must be a string.")
    if (
        not provider_status
        or not provider_status.isascii()
        or not provider_status.isupper()
        or not provider_status.replace("_", "").isalnum()
    ):
        raise ValueError("Provider status must be canonical uppercase.")

    if provider_status == "COMPLETED":
        return "COMPLETED"
    if provider_status in {
        "FAILED",
        "REJECTED",
        "EXPIRED",
        "INSUFFICIENT_BALANCE",
        "PAYER_NOT_FOUND",
        "PAYMENT_NOT_APPROVED",
        "PAYER_LIMIT_REACHED",
        "WALLET_LIMIT_REACHED",
        "RECIPIENT_NOT_FOUND",
        "UNSPECIFIED_FAILURE",
    }:
        return "FAILED"
    if provider_status in {"ACCEPTED", "SUBMITTED", "PROCESSING", "PENDING"}:
        return "PENDING"
    if provider_status in {"IN_RECONCILIATION", "DUPLICATE_IGNORED"}:
        return "NEEDS_REVIEW"
    return "NEEDS_REVIEW"


def validate_state_transition(current: str, target: str) -> str:
    if current not in INTERNAL_TRANSACTION_STATES:
        raise ValueError("Invalid current transaction state.")
    if target not in INTERNAL_TRANSACTION_STATES:
        raise ValueError("Invalid target transaction state.")
    if current in TERMINAL_TRANSACTION_STATES:
        if target != current:
            raise ValueError("Terminal transaction states cannot transition.")
        return target
    if target in {"CREATED", "SUBMITTED"} and target != current:
        raise ValueError("Provider status cannot move a transaction backwards.")
    return target


def validate_currency(currency: str) -> str:
    """Require the exact supported currency code; do not silently normalize it."""
    if not isinstance(currency, str):
        raise TypeError("Currency must be a string.")
    if currency != "GHS":
        raise ValueError("Only GHS is supported in the initial version.")
    return currency


def validate_amount(amount: Decimal, currency: str = "GHS") -> Decimal:
    """Validate a positive, finite amount representable in whole minor units.

    Redundant trailing zeros are permitted. Values are never rounded, and floats
    are rejected at this domain boundary. Provider-specific limits are separate.
    """
    validate_currency(currency)
    if not isinstance(amount, Decimal):
        raise TypeError("Amount must be a Decimal constructed from a string.")
    if not amount.is_finite() or amount <= 0:
        raise ValueError("Amount must be positive and finite.")

    # Inspect the representation without context-dependent arithmetic or rounding.
    _, digits, exponent = amount.as_tuple()
    assert isinstance(exponent, int)  # Non-finite values were rejected above.
    trailing_zeros = 0
    for digit in reversed(digits):
        if digit != 0:
            break
        trailing_zeros += 1
    if exponent + trailing_zeros < -2:
        raise ValueError("GHS amounts must be representable with two decimal places.")
    return amount


def amounts_match(expected: Decimal, actual: Decimal, currency: str = "GHS") -> bool:
    """Compare two valid amounts exactly, with no tolerance or rounding."""
    validate_amount(expected, currency)
    validate_amount(actual, currency)
    return expected == actual
