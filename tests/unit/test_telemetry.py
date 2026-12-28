import json
import logging
from contextlib import closing
from unittest.mock import AsyncMock, MagicMock

import pytest

from relayflow.consumer import consume_one
from relayflow.core.config import Settings
from relayflow.core.telemetry import emit
from relayflow.local_dlq import client
from relayflow.monitor import queue_depth
from relayflow.outbox import OutboxPublisher
from relayflow.queue.sqs import Message


def records(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    return [
        json.loads(record.message)
        for record in caplog.records
        if record.name == "relayflow.metrics"
    ]


def test_emf_valid_shape_and_low_cardinality(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="relayflow.metrics"):
        emit(
            "delivery",
            "attempt_finished",
            {"Example": (1, "Count")},
            delivery_id="dlv_a",
        )
    [record] = records(caplog)
    assert record["Service"] == "delivery"
    assert record["Environment"] == "development"
    assert record["Example"] == 1
    emf = json.loads(caplog.records[-1].message)["_aws"]
    assert isinstance(emf["Timestamp"], int)
    assert emf["CloudWatchMetrics"] == [
        {
            "Namespace": "RelayFlow",
            "Dimensions": [["Service", "Environment"]],
            "Metrics": [{"Name": "Example", "Unit": "Count"}],
        }
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("matched", [0, 1])
@pytest.mark.parametrize("fail", [False, True])
async def test_outbox_metrics_only_for_owned_updates(
    caplog: pytest.LogCaptureFixture, matched: int, fail: bool
) -> None:
    mongo, queue = MagicMock(), MagicMock()
    mongo.database.outbox.find_one_and_update = AsyncMock(
        return_value={"_id": "row", "event_id": "evt_a", "attempts": 1}
    )
    mongo.database.outbox.update_one = AsyncMock(
        return_value=MagicMock(matched_count=matched)
    )
    if fail:
        queue.send_event.side_effect = RuntimeError("credential-not-for-logs")
    with caplog.at_level(logging.INFO, logger="relayflow.metrics"):
        assert await OutboxPublisher(mongo, queue, Settings()).publish_one()
    observed = records(caplog)
    assert len(observed) == matched
    if matched:
        key = "OutboxSendFailureCount" if fail else "OutboxPublishedCount"
        assert observed[0][key] == 1
    assert "credential-not-for-logs" not in caplog.text


@pytest.mark.asyncio
async def test_consumer_rejects_without_logging_payload(
    caplog: pytest.LogCaptureFixture,
) -> None:
    inbox, store = MagicMock(), MagicMock()
    inbox.receive.return_value = Message("private-body", "private-handle")
    with caplog.at_level(logging.INFO, logger="relayflow.metrics"):
        assert not await consume_one(inbox, store)
    [record] = records(caplog)
    assert record["QueueInvalidReferenceCount"] == 1
    assert "private-body" not in caplog.text
    assert "private-handle" not in caplog.text
    inbox.delete.assert_not_called()


@pytest.mark.asyncio
async def test_ack_metric_only_after_delete(caplog: pytest.LogCaptureFixture) -> None:
    inbox, store = MagicMock(), MagicMock()
    event = "evt_" + "a" * 32
    inbox.receive.return_value = Message(json.dumps({"event_id": event}), "handle")
    store.schedule = AsyncMock(return_value=True)
    inbox.delete.side_effect = [RuntimeError("delete failed"), None]
    with caplog.at_level(logging.INFO, logger="relayflow.metrics"):
        with pytest.raises(RuntimeError):
            await consume_one(inbox, store)
        assert not records(caplog)
        assert await consume_one(inbox, store)
    [record] = records(caplog)
    assert record["QueueAcknowledgedCount"] == 1


def test_local_queue_depth_is_read_only() -> None:
    sqs = MagicMock()
    sqs.get_queue_url.return_value = {"QueueUrl": "http://local"}
    sqs.get_queue_attributes.return_value = {
        "Attributes": {
            "ApproximateNumberOfMessages": "5",
            "ApproximateNumberOfMessagesNotVisible": "2",
            "ApproximateNumberOfMessagesDelayed": "1",
        }
    }
    assert queue_depth(sqs, "test") == {"visible": 5, "in_flight": 2, "delayed": 1}
    assert [c[0] for c in sqs.mock_calls] == ["get_queue_url", "get_queue_attributes"]
    with closing(client()) as local:
        assert local.meta.endpoint_url == "http://127.0.0.1:9324"
