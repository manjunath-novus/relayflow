"""Exercise the shared quota with real concurrent MongoDB requests."""

import asyncio
import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import SecretStr

from relayflow.core.config import Settings
from relayflow.db.mongodb import MongoDB
from relayflow.db.rate_limits import TenantRateLimit

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        os.getenv("RELAYFLOW_TEST_MONGO") != "1", reason="local MongoDB opt-in"
    ),
]


async def test_tenant_quota_across_clients_and_new_window() -> None:
    name = "rf_test_" + uuid4().hex
    port = int(os.getenv("RELAYFLOW_TEST_PORT", "27018"))
    settings = Settings(
        mongodb_uri=SecretStr(
            f"mongodb://127.0.0.1:{port}/?replicaSet=rs0&directConnection=true"
        ),
        mongodb_database=name,
    )
    clients = [MongoDB(settings), MongoDB(settings)]
    first, second = clients
    try:
        for client in clients:
            await client.ensure_rate_limit_index()
        # Use the current window to keep the TTL deadline realistic.
        now = datetime.now(UTC).replace(second=59, microsecond=0)
        decisions = await asyncio.gather(
            *(
                TenantRateLimit(clients[i % 2], 5).admit("alpha", now=now)
                for i in range(24)
            )
        )
        assert sum(d.allowed for d in decisions) == 5
        assert all(d.retry_after == 1 for d in decisions)
        assert (await TenantRateLimit(second, 5).admit("beta", now=now)).allowed
        next_window = datetime.fromtimestamp(now.timestamp() + 1, UTC)
        assert (await TenantRateLimit(first, 5).admit("alpha", now=next_window)).allowed
        assert await first.database.rate_limits.count_documents({}) == 3
        info = await first.database.rate_limits.index_information()
        assert info["rate_limit_expiry"]["expireAfterSeconds"] == 0
    finally:
        try:
            await first.client.drop_database(name)
        finally:
            await asyncio.gather(*(client.close() for client in clients))
