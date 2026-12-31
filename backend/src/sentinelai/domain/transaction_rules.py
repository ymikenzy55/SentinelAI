"""Initial GHS payment validation; no provider limits or outcomes are inferred."""

from decimal import Decimal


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
