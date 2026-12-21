"""Opt in only against a local replica set. Each run owns its own database."""

import os
from uuid import uuid4

import pytest
from pydantic import SecretStr
from pymongo.errors import DuplicateKeyError

from relayflow.core.config import Settings
from relayflow.db.mongodb import MongoDB
from relayflow.db.tenants import authenticate, provision


@pytest.mark.skipif(
    os.getenv("RELAYFLOW_TEST_MONGO") != "1", reason="local MongoDB opt-in"
)
@pytest.mark.asyncio
async def test_provision_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    name = "rf_test_" + uuid4().hex
    port = int(os.getenv("RELAYFLOW_TEST_PORT", "27018"))
    uri = f"mongodb://127.0.0.1:{port}/?replicaSet=rs0&directConnection=true"
    mongo = MongoDB(Settings(mongodb_uri=SecretStr(uri), mongodb_database=name))
    db = mongo.database
    try:
        first, key = await provision(mongo, "Alpha")
        second, other = await provision(mongo, "Beta")
        assert first.tenant_id != second.tenant_id
        assert await authenticate(mongo, key.token) == first
        assert await authenticate(mongo, other.token) == second
        row = await db.api_keys.find_one({"_id": key.key_id})
        assert row and key.token not in str(row)
        monkeypatch.setattr("relayflow.db.tenants.issue_key", lambda: key)
        with pytest.raises(DuplicateKeyError):
            await provision(mongo, "Rollback")
        assert await db.tenants.count_documents({}) == 2
        await db.api_keys.update_one({"_id": key.key_id}, {"$set": {"active": False}})
        assert await authenticate(mongo, key.token) is None
        assert await authenticate(mongo, other.token) == second
    finally:
        try:
            await mongo.client.drop_database(name)
        finally:
            await mongo.close()
