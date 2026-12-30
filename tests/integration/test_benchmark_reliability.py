"""Check the benchmark against real transactions without imposing a timing gate."""

import asyncio
import os
from typing import Any, cast
from uuid import uuid4

import pytest
from pydantic import SecretStr

from benchmarks.ingestion import URI, Profile, benchmark
from relayflow.core.config import Settings
from relayflow.core.deliveries import Outcome
from relayflow.db.deliveries import DeliveryStore
from relayflow.db.mongodb import MongoDB

pytestmark = pytest.mark.skipif(
    os.getenv("RELAYFLOW_TEST_MONGO") != "1"
    or os.getenv("RELAYFLOW_TEST_PORT", "27018") != "27018",
    reason="benchmark uses the local Compose replica set on port 27018",
)


@pytest.mark.asyncio
async def test_both_workloads_have_expected_cardinality() -> None:
    report = await benchmark(Profile(requests=8, concurrency=4, runs=1))
    trials = cast(dict[str, list[dict[str, Any]]], report["trials"])
    for case, count in (("unique", 8), ("shared", 1)):
        [row] = trials[case]
        assert row["accepted"] == 8
        assert row["events"] == row["outbox"] == count
        assert row["jobs"] == count * 2
        assert row["p50_ms"] <= row["p95_ms"] <= row["p99_ms"]


@pytest.mark.asyncio
async def test_duplicate_scheduling_preserves_completed_and_leased_jobs() -> None:
    name = "rf_test_" + uuid4().hex
    mongo = MongoDB(Settings(mongodb_uri=SecretStr(URI), mongodb_database=name))
    try:
        db = mongo.database
        await db.events.insert_one(
            {"_id": "evt_1", "tenant_id": "t", "endpoint_ids": ["a", "b"]}
        )
        store = DeliveryStore(mongo)
        assert await store.schedule("evt_1")
        done = await store.claim()
        active = await store.claim()
        assert done and active
        assert await store.finish(done, Outcome("delivered", 200))
        before = await db.deliveries.find().sort("_id").to_list()
        assert all(await asyncio.gather(*(store.schedule("evt_1") for _ in range(8))))
        assert await db.deliveries.find().sort("_id").to_list() == before
        assert await store.claim() is None
        assert await store.finish(active, Outcome("delivered", 204))
        assert await db.deliveries.count_documents({"status": "delivered"}) == 2
    finally:
        try:
            await mongo.client.drop_database(name)
        finally:
            await mongo.close()
