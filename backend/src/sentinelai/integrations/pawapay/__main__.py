"""Local operator-only sandbox probe; never a customer-facing authorization API."""

import argparse
import asyncio
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import ValidationError

from sentinelai.core.config import load_pawapay_settings
from sentinelai.integrations.pawapay.client import PawaPayClient, PawaPayError
from sentinelai.integrations.pawapay.schemas import DepositFound


async def probe(env_file: Path, deposit_id: UUID | None) -> int:
    try:
        settings = load_pawapay_settings(env_file)
    except ValidationError:
        print(
            "CONFIGURATION REQUIRED: check PAWAPAY_API_TOKEN, PAWAPAY_BASE_URL "
            "and HTTP_TIMEOUT_SECONDS. Values are not displayed."
        )
        return 2
    try:
        async with PawaPayClient(settings) as client:
            result = await client.get_deposit(deposit_id or uuid4())
    except PawaPayError as error:
        print(str(error))
        return 1
    if deposit_id is None:
        print("Sandbox connectivity probe completed; no payment was initiated.")
    print(f"Lookup result: {result.status}")
    if isinstance(result, DepositFound):
        print(f"Provider-reported status: {result.data.status}")
    else:
        print(
            "No record found for the queried ID; "
            "this does not indicate payment failure."
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--deposit-id", type=UUID)
    args = parser.parse_args()
    return asyncio.run(probe(args.env_file, args.deposit_id))


if __name__ == "__main__":
    raise SystemExit(main())
