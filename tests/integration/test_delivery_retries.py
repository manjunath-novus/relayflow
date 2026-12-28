"""Retry schedule and lease fencing on an isolated replica-set database."""

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

import pytest
import pytest_asyncio
from pydantic import SecretStr

from relayflow.core.config import Settings
from relayflow.core.deliveries import Outcome
from relayflow.core.retries import RetryPolicy
from relayflow.db.deliveries import DeliveryNotReplayable, DeliveryStore
from relayflow.db.mongodb import MongoDB

pytestmark = [
    pytest.mark.skipif(
        os.getenv("RELAYFLOW_TEST_MONGO") != "1", reason="local MongoDB opt-in"
    ),
    pytest.mark.asyncio,
]
TRANSIENT = Outcome("failed", 503, "http")
PAST = datetime(2000, 1, 1, tzinfo=UTC)


@pytest_asyncio.fixture
async def database() -> AsyncIterator[MongoDB]:
    name = "rf_test_" + uuid4().hex
    port = int(os.getenv("RELAYFLOW_TEST_PORT", "27018"))
    uri = f"mongodb://127.0.0.1:{port}/?replicaSet=rs0&directConnection=true"
    mongo = MongoDB(Settings(mongodb_uri=SecretStr(uri), mongodb_database=name))
    try:
        store = DeliveryStore(mongo, RetryPolicy(max_attempts=2, base_seconds=60))
        await store.ensure_indexes()
        await mongo.database.events.insert_one(
            {"_id": "evt_a", "tenant_id": "alpha", "endpoint_ids": ["ep_a"]}
        )
        assert await store.schedule("evt_a")
        yield mongo
    finally:
        try:
            await mongo.client.drop_database(name)
        finally:
            await mongo.close()


@pytest.fixture
def jobs(database: MongoDB) -> DeliveryStore:
    return DeliveryStore(database, RetryPolicy(max_attempts=2, base_seconds=60))


async def test_due_time_survives_duplicate_and_restart(
    jobs: DeliveryStore, database: MongoDB
) -> None:
    first = await jobs.claim()
    assert first and first.attempt == 1
    with patch("relayflow.core.retries.random.uniform", return_value=55):
        assert await jobs.finish(first, TRANSIENT)
    assert await jobs.schedule(first.event_id)
    assert not await jobs.finish(first, Outcome("delivered", 200))
    assert await jobs.claim() is None
    page = await jobs.page("alpha", "evt_a", None, 10)
    assert page and len(page.items) == 1
    view = page.items[0]
    assert view.status == "retrying" and view.finished_at is None
    assert view.next_retry_at and view.next_retry_at > datetime.now(UTC)
    await jobs.jobs.update_one({}, {"$set": {"available_at": PAST}})
    restarted = DeliveryStore(database, jobs.policy)
    claims = await asyncio.gather(jobs.claim(), restarted.claim())
    [second] = [c for c in claims if c]
    assert second.attempt == 2 and second.delivery_id == first.delivery_id
    assert not await jobs.finish(first, TRANSIENT)
    assert await jobs.finish(second, TRANSIENT)
    row = await jobs.jobs.find_one({})
    assert row and row["status"] == "failed" and row["exhausted"]
    assert "available_at" not in row and "lease_token" not in row
    assert [h["attempt"] for h in row["history"]] == [1, 2]
    failed = await jobs.page("alpha", "evt_a", None, 10, exhausted_only=True)
    assert failed and failed.items[0].exhausted
    history = await jobs.history("alpha", "evt_a", second.delivery_id)
    assert history and history.exhausted and len(history.items) == 2
    assert history.items[0].next_retry_at == view.next_retry_at
    assert history.items[1].next_retry_at is None
    assert not await jobs.history("beta", "evt_a", second.delivery_id)
    assert not await jobs.claim()


async def test_final_claim_crash(jobs: DeliveryStore) -> None:
    for expected in [1, 2]:
        claim = await jobs.claim()
        assert claim and claim.attempt == expected
        await jobs.jobs.update_one({}, {"$set": {"available_at": PAST}})
    assert await jobs.claim() is None
    row = await jobs.jobs.find_one({})
    assert row and row["attempts"] == 2 and row["reason"] == "attempt_limit"
    assert row["exhausted"] and "history" not in row
    assert "lease_token" not in row and "available_at" not in row


async def test_permanent_failure_stops_immediately(jobs: DeliveryStore) -> None:
    job = await jobs.claim()
    assert job and await jobs.finish(job, Outcome("failed", 410, "http"))
    assert await jobs.claim() is None
    row = await jobs.jobs.find_one({})
    assert row and row["status"] == "failed" and not row["exhausted"]
    assert row["attempts"] == 1 and "available_at" not in row


async def test_failed_delivery_replay_is_atomic_and_keeps_history(
    jobs: DeliveryStore, database: MongoDB
) -> None:
    first = await jobs.claim()
    assert first and await jobs.finish(first, Outcome("failed", 410, "http"))

    results = await asyncio.gather(
        jobs.replay("alpha", "evt_a", first.delivery_id),
        jobs.replay("alpha", "evt_a", first.delivery_id),
        return_exceptions=True,
    )
    assert sum(isinstance(result, int) for result in results) == 1
    assert sum(isinstance(result, DeliveryNotReplayable) for result in results) == 1
    assert await jobs.replay("other", "evt_a", first.delivery_id) is None

    replayed = await jobs.page("alpha", "evt_a", None, 10)
    assert replayed and replayed.items[0].status == "pending"
    assert replayed.items[0].attempts == 0 and replayed.items[0].replay_count == 1
    second = await jobs.claim()
    assert second and second.attempt == 1 and second.replay_count == 1
    assert await jobs.finish(second, Outcome("delivered", 204))

    history = await jobs.history("alpha", "evt_a", first.delivery_id)
    assert history and len(history.items) == 2
    assert [entry.replay_count for entry in history.items] == [0, 1]
    assert [entry.attempt for entry in history.items] == [1, 1]
    with pytest.raises(DeliveryNotReplayable):
        await jobs.replay("alpha", "evt_a", first.delivery_id)


async def test_attempt_metrics_follow_durable_state(
    jobs: DeliveryStore, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="relayflow.metrics")
    first = await jobs.claim()
    assert first and await jobs.finish(first, TRANSIENT)
    assert not await jobs.finish(first, Outcome("delivered", 200))
    await jobs.jobs.update_one({}, {"$set": {"available_at": PAST}})
    second = await jobs.claim()
    assert second and await jobs.finish(second, Outcome("delivered", 204))
    observed = [
        json.loads(record.message)
        for record in caplog.records
        if record.name == "relayflow.metrics"
    ]
    assert len(observed) == 2
    retry, success = observed
    assert retry["DeliveryAttemptCount"] == 1
    assert retry["DeliveryRetryScheduledCount"] == 1
    assert retry["DeliveryFailedAttemptCount"] == 1
    assert retry["DeliveryTerminalFailureCount"] == 0
    assert success["DeliverySucceededCount"] == 1
    assert success["DeliveryRetryScheduledCount"] == 0
    assert all(entry["DeliveryAttemptLatencyMs"] >= 0 for entry in observed)
    assert all(
        "lease_token" not in entry and "tenant_id" not in entry for entry in observed
    )


async def test_exhausted_lease_metrics_once(
    jobs: DeliveryStore, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="relayflow.metrics")
    for _ in range(2):
        assert await jobs.claim()
        await jobs.jobs.update_one({}, {"$set": {"available_at": PAST}})
    assert not await jobs.claim()
    assert not await jobs.claim()
    [record] = [
        json.loads(record.message)
        for record in caplog.records
        if record.name == "relayflow.metrics"
    ]
    assert record["DeliveryAttemptLimitCount"] == 1
    assert record["DeliveryTerminalFailureCount"] == 1
    assert "DeliveryAttemptCount" not in record
