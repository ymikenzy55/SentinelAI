"""Local operator-only sandbox probe; never a customer-facing authorization API."""

import argparse
import asyncio
from decimal import Decimal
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


async def initiate(
    env_file: Path,
    *,
    deposit_id: UUID,
    amount: Decimal,
    provider: str,
    phone_number: str,
) -> int:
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
            result = await client.initiate_deposit(
                deposit_id=deposit_id,
                amount=amount,
                currency="GHS",
                provider=provider,
                phone_number=phone_number,
            )
    except (PawaPayError, TypeError, ValueError) as error:
        print(str(error))
        return 1
    print(f"Initiation result: {result.status}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--deposit-id", type=UUID)
    parser.add_argument("--initiate", action="store_true")
    parser.add_argument("--amount", type=Decimal)
    parser.add_argument("--provider")
    parser.add_argument("--phone-number")
    args = parser.parse_args()
    if args.initiate:
        if args.amount is None or not args.provider or not args.phone_number:
            parser.error("--initiate requires --amount, --provider and --phone-number")
        deposit_id = args.deposit_id or uuid4()
        return asyncio.run(
            initiate(
                args.env_file,
                deposit_id=deposit_id,
                amount=args.amount,
                provider=args.provider,
                phone_number=args.phone_number,
            )
        )
    if args.amount or args.provider or args.phone_number:
        parser.error("lookup mode does not accept initiation options")
    return asyncio.run(probe(args.env_file, args.deposit_id))


if __name__ == "__main__":
    raise SystemExit(main())
