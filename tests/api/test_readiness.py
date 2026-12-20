"""Tests for application readiness and database availability."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from relayflow.db.mongodb import MongoDB
from relayflow.main import create_app


@pytest.fixture
def client() -> Iterator[TestClient]:
    """Provide an isolated application test client."""
    with TestClient(create_app()) as test_client:
        yield test_client


def test_readiness_when_database_available(
    client: TestClient,
) -> None:
    """Return HTTP 200 when MongoDB is available."""
    with patch.object(
        MongoDB,
        "ping",
        new_callable=AsyncMock,
        return_value=True,
    ) as ping:
        response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "database": "connected",
    }
    ping.assert_awaited_once()


def test_readiness_when_database_unavailable(
    client: TestClient,
) -> None:
    """Return HTTP 503 when MongoDB is unavailable."""
    with patch.object(
        MongoDB,
        "ping",
        new_callable=AsyncMock,
        return_value=False,
    ):
        response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "database": "unavailable",
    }


def test_liveness_independent_of_database(
    client: TestClient,
) -> None:
    """Keep liveness independent of database availability."""
    with patch.object(
        MongoDB,
        "ping",
        new_callable=AsyncMock,
        return_value=False,
    ) as ping:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    ping.assert_not_awaited()


def test_readiness_recovers_after_database_restoration(
    client: TestClient,
) -> None:
    """Report recovery when database connectivity returns."""
    with patch.object(
        MongoDB,
        "ping",
        new_callable=AsyncMock,
        side_effect=[True, False, True],
    ) as ping:
        healthy = client.get("/ready")
        unavailable = client.get("/ready")
        recovered = client.get("/ready")

    assert healthy.status_code == 200
    assert unavailable.status_code == 503
    assert recovered.status_code == 200
    assert ping.await_count == 3


def test_readiness_documented_in_openapi(
    client: TestClient,
) -> None:
    """Document successful and degraded readiness responses."""
    response = client.get("/openapi.json")

    assert response.status_code == 200

    responses = response.json()["paths"]["/ready"]["get"]["responses"]

    assert "200" in responses
    assert "503" in responses
