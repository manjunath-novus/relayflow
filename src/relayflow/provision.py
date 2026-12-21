"""Operator-only provisioning. Standard output contains a credential."""

import argparse
import asyncio
import json

from pymongo.errors import PyMongoError

from relayflow.core.config import get_settings
from relayflow.db.mongodb import MongoDB
from relayflow.db.tenants import provision


async def run(name: str) -> None:
    mongo = MongoDB(get_settings())
    try:
        identity, key = await provision(mongo, name)
        print(json.dumps({**identity.model_dump(), "api_key": key.token}))
    finally:
        await mongo.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    try:
        asyncio.run(run(parser.parse_args().name))
    except ValueError as exc:
        parser.error(str(exc))
    except PyMongoError:
        parser.error("Provisioning failed. Check MongoDB and replica set status.")
