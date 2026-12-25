from unittest.mock import AsyncMock, MagicMock

import pytest
from botocore.stub import Stubber
from pymongo.errors import ConnectionFailure

from relayflow.consumer import consume_one
from relayflow.core.config import Settings
from relayflow.queue.sqs import Message, SQSQueue

EVENT = "evt_" + "a" * 32
BODY = '{"event_id":"' + EVENT + '"}'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [None, "broken", "{}", '{"event_id":"bad"}', BODY[:-1] + ',"tenant_id":"other"}'],
)
async def test_unusable_input(body: str | None) -> None:
    inbox, store = MagicMock(), MagicMock()
    inbox.receive.return_value = Message(body, "handle") if body else None
    assert not await consume_one(inbox, store)
    store.schedule.assert_not_called()
    inbox.delete.assert_not_called()


@pytest.mark.asyncio
async def test_missing_or_failed_write_retains_message() -> None:
    inbox, store = MagicMock(), MagicMock()
    inbox.receive.return_value = Message(BODY, "handle")
    store.schedule = AsyncMock(side_effect=[False, ConnectionFailure(), TimeoutError()])
    assert not await consume_one(inbox, store)
    for error in (ConnectionFailure, TimeoutError):
        with pytest.raises(error):
            await consume_one(inbox, store)
    inbox.delete.assert_not_called()


@pytest.mark.asyncio
async def test_ack_uses_receipt_after_persistence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    url = "http://127.0.0.1:9324/000000000000/relayflow-test"
    queue = SQSQueue(
        Settings(sqs_endpoint_url="http://127.0.0.1:9324", sqs_queue_url=url)
    )
    store = MagicMock()
    store.schedule = AsyncMock(return_value=True)
    with Stubber(queue.client) as stub:
        stub.add_response(
            "receive_message",
            {"Messages": [{"Body": BODY, "ReceiptHandle": "current"}]},
            {
                "QueueUrl": url,
                "MaxNumberOfMessages": 1,
                "VisibilityTimeout": 30,
                "WaitTimeSeconds": 3,
            },
        )
        stub.add_response(
            "delete_message", {}, {"QueueUrl": url, "ReceiptHandle": "current"}
        )
        assert await consume_one(queue, store)
        store.schedule.assert_awaited_once_with(EVENT)
        stub.assert_no_pending_responses()
