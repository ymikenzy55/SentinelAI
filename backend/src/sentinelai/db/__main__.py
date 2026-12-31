"""Read-only database connectivity check with redacted errors."""

import argparse
import asyncio
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import text

from sentinelai.core.config import load_database_settings
from sentinelai.db.session import create_engine, run_async


async def probe(env_file: Path) -> int:
    engine = None
    try:
        engine = create_engine(load_database_settings(env_file))
        async with asyncio.timeout(15):
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        print("PostgreSQL connectivity: successful")
        return 0
    except ValidationError:
        print("CONFIGURATION REQUIRED: check DATABASE_URL. Values are not displayed.")
        return 2
    except Exception:
        print("PostgreSQL connection failed. Check connectivity and database settings.")
        return 1
    finally:
        if engine is not None:
            await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    return run_async(probe(parser.parse_args().env_file))


if __name__ == "__main__":
    raise SystemExit(main())
