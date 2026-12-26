import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from relayflow.db.deliveries import DeliveryStore
from relayflow.local_dlq import inspect_policy


def test_conflicting_policy_preserved() -> None:
    client = MagicMock()
    client.get_queue_url.return_value = {"QueueUrl": "local"}
    client.get_queue_attributes.side_effect = [
        {
            "Attributes": {
                "RedrivePolicy": json.dumps(
                    {"deadLetterTargetArn": "another-target", "maxReceiveCount": 5}
                )
            }
        },
        {"Attributes": {"QueueArn": "intended", "ApproximateNumberOfMessages": "0"}},
    ]
    with pytest.raises(RuntimeError, match="Unexpected redrive"):
        inspect_policy(client, "source", configure=True)
    client.create_queue.assert_not_called()
    client.set_queue_attributes.assert_not_called()
    client.receive_message.assert_not_called()


@pytest.mark.asyncio
async def test_history_supports_legacy_records_and_filters_secrets() -> None:
    store = DeliveryStore(MagicMock())
    entry = {
        "status": "failed",
        "reason": "http",
        "http_status": 404,
        "finished_at": datetime(2026, 1, 1, tzinfo=UTC),
        "lease_token": "private",
    }
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            store.jobs,
            "find_one",
            AsyncMock(return_value={"attempts": 2, "history": [entry]}),
        )
        history = await store.history("alpha", "evt_a", "dlv_1")
    assert history and history.attempts == 2 and not history.exhausted
    assert history.items[0].attempt is None and history.items[0].started_at is None
    assert "private" not in history.model_dump_json()
