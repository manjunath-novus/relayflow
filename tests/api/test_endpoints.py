"""HTTP contract and tenant filters for webhook endpoints."""

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import ConnectionFailure
from pymongo.results import UpdateResult

from relayflow.api.tenants import current_principal
from relayflow.db.credentials import Principal
from relayflow.db.tenants import Identity
from relayflow.main import create_app

URL = "/v1/endpoints"
VALID = {
    "url": "https://example.com/hooks",
    "event_types": ["user.created", "order.paid"],
}


def actor() -> Principal:
    return Principal(Identity(tenant_id="alpha", name="A", key_id="rf_demo"), "test")


def test_requires_credentials() -> None:
    with TestClient(create_app()) as client:
        assert client.post(URL, json=VALID).status_code == 401


@pytest.mark.parametrize(
    "invalid",
    [
        {"url": "http://example.com"},
        {"url": "https://example.com:8080/hook"},
        {"url": "https://user:pass@example.com"},
        {"url": "https://example.com/?a=b"},
        {"url": "https://example.com/#part"},
        {"event_types": []},
        {"event_types": ["a.created", "a.created"]},
        {"event_types": ["Order created"]},
        {"event_types": [f"event.type{i}" for i in range(33)]},
        {"tenant_id": "beta"},
        {"active": True},
    ],
)
def test_bad_config(invalid: dict[str, object]) -> None:
    app = create_app()
    app.dependency_overrides[current_principal] = actor
    with TestClient(app) as client:
        assert client.post(URL, json={**VALID, **invalid}).status_code == 422


def test_endpoint_contract() -> None:
    app = create_app()
    app.dependency_overrides[current_principal] = actor
    with (
        patch("relayflow.core.destinations.resolve", return_value={"1.1.1.1"}),
        patch("relayflow.main.MongoDB") as factory,
        TestClient(app) as client,
    ):
        mongo = factory.return_value
        mongo.close = AsyncMock()
        collection = mongo.database.endpoints
        insert = collection.insert_one = AsyncMock()
        res = client.post(URL, json=VALID, headers={"X-Tenant-Id": "beta"})
        assert res.status_code == 201
        assert insert.await_args is not None
        record = insert.await_args.args[0]
        assert record["tenant_id"] == "alpha"
        assert record["event_types"] == ["order.paid", "user.created"]
        assert "tenant_id" not in res.json()
        scope = {"_id": record["_id"], "tenant_id": "alpha"}
        path = URL + "/" + record["_id"]
        find = collection.find_one = AsyncMock(return_value=record)
        assert client.get(path).json() == res.json()
        find.assert_awaited_once_with(scope)
        update = collection.find_one_and_update = AsyncMock(return_value=None)
        assert client.put(path, json=VALID).status_code == 404
        assert update.await_args is not None
        assert update.await_args.args[0] == {**scope, "active": True}
        delete = collection.update_one = AsyncMock(
            return_value=UpdateResult({"n": 1}, True)
        )
        assert client.delete(path).status_code == 204
        delete.assert_awaited_once_with(scope, {"$set": {"active": False}})
        find.side_effect = ConnectionFailure("internal details")
        failed = client.get(path)
        assert failed.status_code == 503
        assert "internal details" not in failed.text
