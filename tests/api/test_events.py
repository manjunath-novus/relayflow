"""Bounded request parsing, tenant scoping and receipt behaviour."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import ConnectionFailure

from relayflow.api.tenants import current_principal
from relayflow.core.events import MAX_BYTES, MAX_MATCHES
from relayflow.db.credentials import Principal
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
        db = factory.return_value.database
        db.events.insert_one = AsyncMock()
        db.events.find_one = AsyncMock(return_value=None)
        db.endpoints.find.return_value.limit.return_value.to_list = AsyncMock(
            return_value=[]
        )
        yield client, db


def test_public_access_denied() -> None:
    with TestClient(create_app()) as http:
        assert http.post(URL, json=BODY).status_code == 401
        assert http.get(URL + "/evt_unknown").status_code == 401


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
        {"tenant_id": "alpha", "active": True, "event_types": "order.paid"}, {"_id": 1}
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
