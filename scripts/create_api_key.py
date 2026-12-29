"""Create a platform API key from the server. Use it to make the first owner key:
`pixi run create-key --role owner --name admin`. The key goes to stdout once."""

import argparse
import asyncio

from backend.auth import create_api_key
from backend.db.init import init_postgres
from backend.db.postgres import get_pool, init_pool


async def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--name", required=True, help="who or what uses the key")
    p.add_argument(
        "--role",
        default="viewer",
        choices=["viewer", "contributor", "admin", "owner"],
    )
    p.add_argument("--expires-in-days", type=int)
    args = p.parse_args()
    await init_pool()
    try:
        await init_postgres()
        _, key = await create_api_key(args.name, args.role, args.expires_in_days)
        print(key)
    finally:
        await (await get_pool()).close()


if __name__ == "__main__":
    asyncio.run(main())
