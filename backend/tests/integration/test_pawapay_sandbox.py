"""Opt-in real sandbox test. Never enabled by the ordinary test command."""

import asyncio
import os
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from sentinelai.core.config import load_pawapay_settings
from sentinelai.integrations.pawapay.client import PawaPayClient, PawaPayError
from sentinelai.integrations.pawapay.schemas import DepositInitiation, DepositNotFound


@pytest.mark.skipif(
    os.getenv("SENTINELAI_RUN_SANDBOX") != "1",
    reason="Real sandbox test requires explicit opt-in and local credentials.",
)
def test_real_sandbox_connectivity():
    try:
        settings = load_pawapay_settings(Path(__file__).resolve().parents[3] / ".env")
    except ValidationError:
        pytest.fail(
            "PawaPay sandbox configuration is missing or invalid.", pytrace=False
        )

    async def run():
        async with PawaPayClient(settings) as client:
            return await client.get_deposit(uuid4())

    try:
        result = asyncio.run(run())
    except PawaPayError as error:
        pytest.fail(str(error), pytrace=False)
    # A fresh random ID is deliberately not an operational payment fixture.
    assert isinstance(result, DepositNotFound)


@pytest.mark.skipif(
    os.getenv("SENTINELAI_RUN_SANDBOX") != "1",
    reason="Real sandbox test requires explicit opt-in and local credentials.",
)
def test_real_sandbox_deposit_initiation():
    try:
        settings = load_pawapay_settings(Path(__file__).resolve().parents[3] / ".env")
    except ValidationError:
        pytest.fail(
            "PawaPay sandbox configuration is missing or invalid.", pytrace=False
        )

    async def run():
        async with PawaPayClient(settings) as client:
            result = await client.initiate_deposit(
                deposit_id=uuid4(),
                amount=Decimal("1.00"),
                currency="GHS",
                provider="MTN_MOMO_GHA",
                phone_number="233593456789",
            )
            assert isinstance(result, DepositInitiation)
            assert result.status in {
                "ACCEPTED",
                "REJECTED",
                "DUPLICATE_IGNORED",
            }

    try:
        asyncio.run(run())
    except PawaPayError as error:
        pytest.fail(str(error), pytrace=False)
