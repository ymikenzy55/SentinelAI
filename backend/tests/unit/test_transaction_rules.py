from decimal import Decimal, localcontext

import pytest

from sentinelai.domain.transaction_rules import (
    amounts_match,
    map_provider_status_to_internal_state,
    validate_amount,
    validate_currency,
    validate_state_transition,
)


@pytest.mark.parametrize("value", ["0.01", "250", "250.50", "250.5000", "1E+3"])
def test_valid_amount_is_preserved(value):
    amount = Decimal(value)
    assert validate_amount(amount) is amount


@pytest.mark.parametrize(
    "value", ["0", "-0", "-1", "NaN", "sNaN", "Infinity", "-Infinity"]
)
def test_nonpositive_and_nonfinite_amounts_are_rejected(value):
    with pytest.raises(ValueError, match="positive and finite"):
        validate_amount(Decimal(value))


@pytest.mark.parametrize("value", ["0.001", "250.501", "1.00001", "1E-1000"])
def test_fractional_minor_units_are_rejected_without_rounding(value):
    with pytest.raises(ValueError, match="two decimal places"):
        validate_amount(Decimal(value))


@pytest.mark.parametrize("value", [0.1, 250, "250.00", True, None])
def test_nondecimal_inputs_are_rejected(value):
    with pytest.raises(TypeError, match="Decimal"):
        validate_amount(value)


@pytest.mark.parametrize("value", ["USD", "ghs", " GHS", "GHS ", "", "XXX"])
def test_unsupported_or_noncanonical_currency_is_rejected(value):
    with pytest.raises(ValueError, match="Only GHS"):
        validate_currency(value)


def test_currency_type_is_checked():
    with pytest.raises(TypeError, match="string"):
        validate_currency(None)


def test_supported_currency():
    assert validate_currency("GHS") == "GHS"


def test_amount_validation_checks_currency():
    with pytest.raises(ValueError, match="Only GHS"):
        validate_amount(Decimal("250"), "USD")


def test_equivalent_representations_match():
    assert amounts_match(Decimal("250.50"), Decimal("250.5000"))


def test_one_minor_unit_difference_does_not_match():
    assert not amounts_match(Decimal("250.50"), Decimal("250.51"))


@pytest.mark.parametrize("invalid_first", [True, False])
def test_comparison_rejects_invalid_amounts(invalid_first):
    values = [Decimal("250.001"), Decimal("250.00")]
    if not invalid_first:
        values.reverse()
    with pytest.raises(ValueError):
        amounts_match(*values)


def test_decimal_context_does_not_round_away_invalid_precision():
    with localcontext() as context:
        context.prec = 2
        assert validate_amount(Decimal("12345678901234567890.12"))
        with pytest.raises(ValueError, match="two decimal places"):
            validate_amount(Decimal("12345678901234567890.123"))


@pytest.mark.parametrize(
    "provider_status,internal_state",
    [
        ("ACCEPTED", "PENDING"),
        ("SUBMITTED", "PENDING"),
        ("PROCESSING", "PENDING"),
        ("COMPLETED", "COMPLETED"),
        ("FAILED", "FAILED"),
        ("REJECTED", "FAILED"),
        ("IN_RECONCILIATION", "NEEDS_REVIEW"),
        ("FUTURE_STATUS", "NEEDS_REVIEW"),
    ],
)
def test_provider_status_mapping_is_explicit(provider_status, internal_state):
    assert map_provider_status_to_internal_state(provider_status) == internal_state


@pytest.mark.parametrize(
    "provider_status", ["", "completed", "COM PLETED", "COMPLETED\n"]
)
def test_provider_status_requires_canonical_ascii(provider_status):
    with pytest.raises((TypeError, ValueError)):
        map_provider_status_to_internal_state(provider_status)


def test_terminal_state_cannot_be_overwritten():
    assert validate_state_transition("COMPLETED", "COMPLETED") == "COMPLETED"
    with pytest.raises(ValueError, match="Terminal"):
        validate_state_transition("COMPLETED", "FAILED")
