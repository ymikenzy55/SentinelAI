"""Opt-in real sandbox test. Never enabled by the ordinary test command."""

import asyncio
import os
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from sentinelai.core.config import load_pawapay_settings
from sentinelai.integrations.pawapay.client import PawaPayClient, PawaPayError
from sentinelai.integrations.pawapay.schemas import DepositNotFound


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
