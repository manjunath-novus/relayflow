"""Race two writes authenticated before either update starts."""

import asyncio
import os
from uuid import uuid4

import pytest
from pydantic import SecretStr

from relayflow.core.config import Settings
from relayflow.core.keys import digest
from relayflow.db.credentials import Principal, revoke, rotate
from relayflow.db.mongodb import MongoDB
from relayflow.db.tenants import authenticate, provision


@pytest.mark.skipif(
    os.getenv("RELAYFLOW_TEST_MONGO") != "1", reason="local MongoDB opt-in"
)
@pytest.mark.asyncio
async def test_key_changes_are_atomic() -> None:
    name = "rf_test_" + uuid4().hex
    port = int(os.getenv("RELAYFLOW_TEST_PORT", "27018"))
    uri = f"mongodb://127.0.0.1:{port}/?replicaSet=rs0&directConnection=true"
    mongo = MongoDB(Settings(mongodb_uri=SecretStr(uri), mongodb_database=name))
    try:
        first, old = await provision(mongo, "Alpha")
        second, other = await provision(mongo, "Beta")
        actor = Principal(first, digest(old.token))
        foreign = first.model_copy(update={"tenant_id": second.tenant_id})
        assert not await revoke(mongo, Principal(foreign, actor.fingerprint))
        attempts = await asyncio.gather(rotate(mongo, actor), rotate(mongo, actor))
        winners = [key for key in attempts if key is not None]
        assert len(winners) == 1
        new = winners[0]
        assert await authenticate(mongo, old.token) is None
        assert not await revoke(mongo, actor)
        assert await authenticate(mongo, new.token) == first
        current = Principal(first, digest(new.token))
        replacement, revoked = await asyncio.gather(
            rotate(mongo, current), revoke(mongo, current)
        )
        assert (replacement is not None) != revoked
        if replacement:
            assert await authenticate(mongo, replacement.token) == first
            assert await revoke(mongo, Principal(first, digest(replacement.token)))
            assert await authenticate(mongo, replacement.token) is None
        assert await authenticate(mongo, new.token) is None
        assert await authenticate(mongo, other.token) == second
    finally:
        try:
            await mongo.client.drop_database(name)
        finally:
            await mongo.close()
