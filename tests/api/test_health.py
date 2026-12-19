"""Integration tests for the health endpoint."""

from collections.abc import Iterator
from importlib.metadata import version

import pytest
from fastapi.testclient import TestClient

from relayflow.core.config import get_settings
from relayflow.main import create_app


@pytest.fixture
def client() -> Iterator[TestClient]:
    """Provide an isolated test client."""
    with TestClient(create_app()) as test_client:
        yield test_client


def test_health_returns_success(client: TestClient) -> None:
    """Verify that the health endpoint is available."""
    response = client.get("/health")

    assert response.status_code == 200


def test_health_response_body(client: TestClient) -> None:
    """Verify the health response structure and values."""
    response = client.get("/health")

    assert response.json() == {
        "status": "ok",
        "service": get_settings().app_name,
        "version": version("relayflow"),
    }


def test_health_returns_json(client: TestClient) -> None:
    """Verify that the endpoint returns JSON."""
    response = client.get("/health")

    assert response.headers["content-type"] == "application/json"


def test_health_rejects_post(client: TestClient) -> None:
    """Verify that unsupported HTTP methods are rejected."""
    response = client.post("/health")

    assert response.status_code == 405


def test_health_in_openapi_schema(client: TestClient) -> None:
    """Verify that the health endpoint is documented."""
    response = client.get("/openapi.json")

    assert response.status_code == 200
    assert "/health" in response.json()["paths"]
    assert "get" in response.json()["paths"]["/health"]
