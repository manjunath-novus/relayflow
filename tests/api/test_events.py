"""Bounded request parsing, tenant scoping and receipt behaviour."""

from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import ConnectionFailure, DuplicateKeyError

from relayflow.api.tenants import current_principal
from relayflow.core.events import MAX_BYTES, MAX_MATCHES, EventInput, fingerprint
from relayflow.db.credentials import Principal
from relayflow.db.deliveries import DeliveryNotReplayable
from relayflow.db.tenants import Identity
from relayflow.main import create_app

URL = "/v1/events"
BODY = {"type": "order.paid", "data": {"amount": 500}}
Case = tuple[TestClient, MagicMock]


@pytest.fixture
def account() -> Iterator[Case]:
    app = create_app()

    def actor() -> Principal:
        return Principal(Identity(tenant_id="alpha", name="A", key_id="a"), "test")

    app.dependency_overrides[current_principal] = actor
    with patch("relayflow.main.MongoDB") as factory, TestClient(app) as client:
        factory.return_value.close = AsyncMock()
        factory.return_value.ensure_event_index = AsyncMock()
        factory.return_value.ensure_rate_limit_index = AsyncMock()
        session = MagicMock()
        session.__aenter__ = AsyncMock(return_value=session)
        session.__aexit__ = AsyncMock(return_value=False)

        async def run_transaction(callback: Any) -> Any:
            return await callback(session)

        session.with_transaction = AsyncMock(side_effect=run_transaction)
        factory.return_value.client.start_session.return_value = session
        db = factory.return_value.database
        db.rate_limits.with_options.return_value.find_one_and_update = AsyncMock(
            return_value={"count": 1}
        )
        db.events.insert_one = AsyncMock()
        db.outbox.insert_one = AsyncMock()
        db.events.find_one = AsyncMock(return_value=None)
        db.endpoints.find.return_value.limit.return_value.to_list = AsyncMock(
            return_value=[]
        )
        yield client, db


def test_public_access_denied() -> None:
    with TestClient(create_app()) as http:
        assert http.post(URL, json=BODY).status_code == 401
        assert http.get(URL + "/evt_unknown").status_code == 401
        assert http.get(URL + "/evt_unknown/deliveries").status_code == 401


def test_delivery_access(account: Case) -> None:
    http, db = account
    path = URL + "/evt_unknown/deliveries"
    assert http.get(path).status_code == 404
    db.events.find_one.assert_awaited_once_with(
        {"tenant_id": "alpha", "_id": "evt_unknown"}, {"_id": 1}
    )
    db.events.find_one.side_effect = ConnectionFailure("private detail")
    response = http.get(path)
    assert response.status_code == 503 and "private detail" not in response.text


def test_replay_delivery_contract(account: Case) -> None:
    http, _ = account
    path = URL + "/evt_owned/deliveries/dlv_owned/replay"
    with patch(
        "relayflow.api.events.DeliveryStore.replay",
        new=AsyncMock(return_value=2),
    ) as replay:
        response = http.post(path)
    assert response.status_code == 202
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "delivery_id": "dlv_owned",
        "status": "pending",
        "replay_count": 2,
    }
    replay.assert_awaited_once_with("alpha", "evt_owned", "dlv_owned")


def test_replay_errors_do_not_leak_tenant_data(account: Case) -> None:
    http, _ = account
    path = URL + "/evt_owned/deliveries/dlv_owned/replay"
    with patch(
        "relayflow.api.events.DeliveryStore.replay",
        new=AsyncMock(side_effect=DeliveryNotReplayable),
    ):
        conflict = http.post(path)
    assert conflict.status_code == 409
    with patch(
        "relayflow.api.events.DeliveryStore.replay", new=AsyncMock(return_value=None)
    ):
        missing = http.post(path)
    assert missing.status_code == 404


@pytest.mark.parametrize(
    "raw",
    [
        b'{"type":"bad","data":{}}',
        b'{"type":"a.b","data":[]}',
        b'{"type":"a.b","data":{},"tenant_id":"other"}',
        b'{"type":"a.b","data":{"v":1,"v":2}}',
        b'{"type":"a.b","data":{"v":1e999}}',
        b'{"type":"a.b","data":{"v":9223372036854775808}}',
        b'{"type":"a.b","data":{"$op":1}}',
        b'{"type":"a.b","data":{"v":"\\ud800"}}',
        b'{"type":"a.b","data":{"v":' + b"[" * 40 + b"]" * 40 + b"}}",
        b"{",
        b"\xff",
    ],
)
def test_invalid_event(account: Case, raw: bytes) -> None:
    http, db = account
    assert (
        http.post(
            URL, content=raw, headers={"Content-Type": "application/json"}
        ).status_code
        == 422
    )
    db.endpoints.find.assert_not_called()
    db.events.insert_one.assert_not_awaited()


def test_body_limit(account: Case) -> None:
    http, db = account
    assert http.post(URL, content=b"abc").status_code == 415
    headers = {"Content-Type": "application/json"}
    raw = b'{"type":"a.b","data":{}}'.ljust(MAX_BYTES)
    assert http.post(URL, content=raw + b" ", headers=headers).status_code == 413
    res = http.post(URL, content=raw, headers=headers)
    assert res.status_code == 202 and res.json()["matched_count"] == 0
    db.events.insert_one.assert_awaited_once()


def test_snapshot_and_retrieval(account: Case) -> None:
    http, db = account
    db.endpoints.find.return_value.limit.return_value.to_list.return_value = [
        {"_id": "ep_1"}
    ]
    res = http.post(URL, json=BODY, headers={"X-Tenant-ID": "beta"})
    db.endpoints.find.assert_called_once_with(
        {"tenant_id": "alpha", "active": True, "event_types": "order.paid"},
        {"_id": 1, "revision": 1},
    )
    assert res.status_code == 202 and res.json()["matched_count"] == 1
    doc = db.events.insert_one.await_args.args[0]
    assert doc["tenant_id"] == "alpha" and doc["endpoint_ids"] == ["ep_1"]
    path = res.headers["location"]
    assert http.get(path).status_code == 404
    db.events.find_one.assert_awaited_once_with(
        {"_id": doc["_id"], "tenant_id": "alpha"}
    )
    db.events.find_one.return_value = doc
    result = http.get(path)
    assert result.json()["data"] == BODY["data"]
    assert "endpoint_ids" not in result.json() and "tenant_id" not in result.json()
    assert result.headers["cache-control"] == "no-store"


def test_fanout_limit(account: Case) -> None:
    http, db = account
    db.endpoints.find.return_value.limit.return_value.to_list.return_value = [{}] * (
        MAX_MATCHES + 1
    )
    assert http.post(URL, json=BODY).status_code == 422
    db.events.insert_one.assert_not_awaited()


def test_store_failure(account: Case) -> None:
    http, db = account
    db.events.insert_one.side_effect = ConnectionFailure("private details")
    res = http.post(URL, json=BODY)
    assert res.status_code == 503 and "private details" not in res.text


@pytest.mark.parametrize("bad", ["", "a b", "a" * 129, "/"])
def test_key_format(account: Case, bad: str) -> None:
    http, db = account
    res = http.post(URL, json=BODY, headers={"Idempotency-Key": bad})
    assert res.status_code == 422
    db.events.insert_one.assert_not_awaited()


def test_repeated_header(account: Case) -> None:
    http, _ = account
    res = http.post(
        URL, json=BODY, headers=[("Idempotency-Key", "a"), ("Idempotency-Key", "b")]
    )
    assert res.status_code == 422


def test_cached_receipt(account: Case) -> None:
    http, db = account
    headers = {"Idempotency-Key": "order:17"}
    res = http.post(
        URL, json={"type": "order.paid", "data": {"a": 1, "b": [2, 3]}}, headers=headers
    )
    assert res.status_code == 202
    doc = db.events.insert_one.await_args.args[0]
    db.events.find_one.return_value = doc
    again = http.post(
        URL, json={"data": {"b": [2, 3], "a": 1}, "type": "order.paid"}, headers=headers
    )
    assert again.json() == res.json()
    assert again.headers["location"] == res.headers["location"]
    changed = {"type": "order.paid", "data": {"a": 1, "b": [3, 2]}}
    assert http.post(URL, json=changed, headers=headers).status_code == 409
    assert http.post(URL, json=BODY, headers=headers).status_code == 409
    db.endpoints.find.assert_called_once()
    db.events.insert_one.assert_awaited_once()


@pytest.mark.parametrize("case", ["same", "different", "unrelated"])
def test_duplicate_insert(account: Case, case: str) -> None:
    http, db = account
    headers = {"Idempotency-Key": "checkout-1"}
    winner = {
        "_id": "evt_winner",
        "fingerprint": fingerprint(EventInput.model_validate(BODY)),
        "endpoint_ids": ["ep_first"],
    }
    if case == "different":
        winner["fingerprint"] = "different"
    db.events.find_one.side_effect = [None, None if case == "unrelated" else winner]
    db.events.insert_one.side_effect = DuplicateKeyError("internal duplicate")
    res = http.post(URL, json=BODY, headers=headers)
    assert res.status_code == {"same": 202, "different": 409, "unrelated": 503}[case]
    if case == "same":
        assert res.json() == {
            "event_id": "evt_winner",
            "matched_count": 1,
            "status": "accepted",
        }
    assert "internal duplicate" not in res.text


def test_write_quota_blocks_publish_and_replay(account: Case) -> None:
    http, db = account
    counter = db.rate_limits.with_options.return_value
    counter.find_one_and_update.return_value = {"count": 100_001}
    for path in (URL, URL + "/evt_a/deliveries/dlv_a/replay"):
        response = http.post(path, json=BODY, headers={"X-Tenant-ID": "beta"})
        assert response.status_code == 429
        assert 1 <= int(response.headers["Retry-After"]) <= 60
        assert response.headers["Cache-Control"] == "no-store"
    db.events.insert_one.assert_not_awaited()
    db.events.find_one.assert_not_awaited()
    key = counter.find_one_and_update.await_args.args[0]["_id"]
    assert key.startswith("alpha:")


def test_quota_storage_failure_is_closed(account: Case) -> None:
    http, db = account
    counter = db.rate_limits.with_options.return_value
    counter.find_one_and_update.side_effect = ConnectionFailure("private detail")
    response = http.post(URL, json=BODY)
    assert response.status_code == 503
    assert "private detail" not in response.text
    db.events.insert_one.assert_not_awaited()
