"""DNS answers are controlled. These tests never contact a destination."""

import socket
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from relayflow.api.tenants import current_principal
from relayflow.db.credentials import Principal
from relayflow.db.tenants import Identity
from relayflow.main import create_app

PATH = "/v1/endpoints"


def actor() -> Principal:
    return Principal(Identity(tenant_id="alpha", name="A", key_id="rf_demo"), "test")


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "x.localhost",
        "db.internal",
        "127.0.0.1",
        "[::1]",
        "10.0.0.1",
        "example.com.",
        "1.1.1.1",
    ],
)
def test_hostname_policy(host: str) -> None:
    app = create_app()
    app.dependency_overrides[current_principal] = actor
    with patch("relayflow.core.destinations.resolve") as dns, TestClient(app) as client:
        res = client.post(
            PATH, json={"url": f"https://{host}/", "event_types": ["order.paid"]}
        )
        assert res.status_code == 422
        dns.assert_not_called()


@pytest.mark.parametrize(
    "answers",
    [
        set(),
        {"127.0.0.1"},
        {"10.1.2.3"},
        {"::1"},
        {"fd00::1"},
        {"fe80::1"},
        {"169.254.169.254"},
        {"100.64.0.1"},
        {"224.0.0.1"},
        {"::ffff:127.0.0.1"},
        {"1.1.1.1", "fd00::1"},
    ],
)
def test_reject_any_unsafe_answer(answers: set[str]) -> None:
    app = create_app()
    app.dependency_overrides[current_principal] = actor
    with (
        patch("relayflow.core.destinations.resolve", return_value=answers),
        TestClient(app) as client,
    ):
        body = {"url": "https://example.com/hook", "event_types": ["order.paid"]}
        assert client.post(PATH, json=body).status_code == 422
        assert client.put(PATH + "/ep_example", json=body).status_code == 422


@pytest.mark.parametrize(
    ("error", "status"),
    [(TimeoutError(), 503), (socket.gaierror(socket.EAI_NONAME, "missing"), 422)],
)
def test_resolution_failure(error: OSError, status: int) -> None:
    app = create_app()
    app.dependency_overrides[current_principal] = actor
    with (
        patch("relayflow.core.destinations.resolve", side_effect=error),
        TestClient(app) as client,
    ):
        res = client.post(
            PATH, json={"url": "https://example.com", "event_types": ["order.paid"]}
        )
        assert res.status_code == status


def test_list_contract() -> None:
    app = create_app()
    with TestClient(app) as client:
        assert client.get(PATH).status_code == 401
    app.dependency_overrides[current_principal] = actor
    with patch("relayflow.main.MongoDB") as factory, TestClient(app) as client:
        mongo = factory.return_value
        mongo.close = AsyncMock()
        find = mongo.database.endpoints.find
        cursor = find.return_value
        rows = [
            {
                "_id": "ep_" + str(i) * 32,
                "url": "https://example.com",
                "created_at": datetime.now(UTC),
                "active": True,
                "event_types": ["order.paid"],
            }
            for i in range(1, 3)
        ]
        cursor.sort.return_value.limit.return_value.to_list = AsyncMock(
            return_value=rows
        )
        for param in ("limit=0", "limit=101", "cursor=wrong", "event_type=bad"):
            assert client.get(PATH + "?" + param).status_code == 422
        find.assert_not_called()
        after = "ep_" + "0" * 32
        response = client.get(PATH + "?limit=1&event_type=order.paid&cursor=" + after)
        assert response.status_code == 200
        assert response.json()["next_cursor"] == rows[0]["_id"]
        assert len(response.json()["items"]) == 1
        find.assert_called_once_with(
            {
                "tenant_id": "alpha",
                "active": True,
                "event_types": "order.paid",
                "_id": {"$gt": after},
            }
        )
        cursor.sort.assert_called_once_with("_id", 1)
        cursor.sort.return_value.limit.assert_called_once_with(2)
