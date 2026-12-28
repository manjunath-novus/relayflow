import asyncio
import ssl
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import HttpUrl

from relayflow.core.deliveries import Claim, Outcome
from relayflow.core.destinations import ResolutionUnavailable, UnsafeDestination
from relayflow.core.endpoints import EndpointConfig
from relayflow.delivery import DeliveryWorker
from relayflow.https import WebhookSender

JOB = Claim("dlv_a", "alpha", "evt_a", "ep_a", "lease", 1, datetime.now(UTC))
TARGET = EndpointConfig(
    url=HttpUrl("https://example.com/pay"), event_types=["order.paid"]
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (201, Outcome("delivered", 201)),
        (301, Outcome("failed", 301, "http")),
        (429, Outcome("failed", 429, "http")),
        (500, Outcome("failed", 500, "http")),
        (UnsafeDestination(), Outcome("skipped", reason="unsafe_destination")),
        (ResolutionUnavailable(), Outcome("failed", reason="dns")),
        (ssl.SSLCertVerificationError(), Outcome("failed", reason="certificate")),
        (OSError("secret"), Outcome("failed", reason="transport")),
    ],
)
async def test_outcomes(result: int | Exception, expected: Outcome) -> None:
    store, sender = AsyncMock(), AsyncMock()
    store.claim.return_value = JOB
    store.load.return_value = (TARGET, b"{}", b"secret" * 5)
    sender.post.side_effect = [result]
    assert await DeliveryWorker(store, sender, 1).deliver_one()
    store.finish.assert_awaited_once_with(JOB, expected)
    sender.post.assert_awaited_once_with(TARGET, b"{}", JOB.delivery_id, b"secret" * 5)


@pytest.mark.asyncio
async def test_request_deadline() -> None:
    async def slow(*args: object) -> int:
        await asyncio.sleep(1)
        return 200

    store, sender = AsyncMock(), AsyncMock()
    store.load.return_value = (TARGET, b"{}", b"secret" * 5)
    sender.post.side_effect = slow
    assert await DeliveryWorker(store, sender, 0.02).attempt(JOB) == Outcome(
        "failed", reason="timeout"
    )


@pytest.mark.asyncio
async def test_rechecks_all_dns_results_before_dialing() -> None:
    with (
        patch(
            "relayflow.core.destinations.resolve", return_value={"1.1.1.1", "127.0.0.1"}
        ),
        patch("relayflow.https.open_connection") as dial,
        pytest.raises(UnsafeDestination),
    ):
        await WebhookSender().post(TARGET, b"{}", "dlv_a", b"secret" * 5)
    dial.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        b"HTTP/1.1 302 Found\r\nLocation: https://example.com/next\r\n\r\n",
        b"HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 204 No Content\r\n\r\n",
    ],
)
async def test_pinned_address_and_no_redirects(response: bytes) -> None:
    reader = asyncio.StreamReader()
    reader.feed_data(response)
    reader.feed_eof()
    writer = MagicMock()
    writer.drain = AsyncMock()
    sender = WebhookSender()
    with (
        patch("relayflow.core.destinations.resolve", return_value={"1.1.1.1"}) as dns,
        patch("relayflow.https.open_connection", return_value=(reader, writer)) as dial,
    ):
        code = await sender.post(TARGET, b"{}", "dlv_a", b"secret" * 5)
    assert code == (302 if b"302" in response else 204)
    dns.assert_awaited_once_with("example.com")
    dial.assert_awaited_once()
    assert dial.await_args is not None
    assert dial.await_args.args == ("1.1.1.1", 443)
    assert dial.await_args.kwargs["server_hostname"] == "example.com"
    assert sender.context.check_hostname
    writer.close.assert_called_once()


@pytest.mark.asyncio
async def test_changed_destination_never_dials() -> None:
    store, sender = AsyncMock(), AsyncMock()
    store.load.return_value = None
    result = await DeliveryWorker(store, sender, 1).attempt(JOB)
    assert result == Outcome("skipped", reason="inactive_or_changed")
    sender.post.assert_not_awaited()
