"""Exercise HTTP, real bearer authentication and MongoDB in one test."""

import os
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from relayflow.core.config import Settings
from relayflow.db.mongodb import MongoDB
from relayflow.db.tenants import provision
from relayflow.main import create_app


@pytest.mark.skipif(
    os.getenv("RELAYFLOW_TEST_MONGO") != "1", reason="local MongoDB opt-in"
)
def test_endpoint_lifecycle() -> None:
    name = "rf_test_" + uuid4().hex
    port = int(os.getenv("RELAYFLOW_TEST_PORT", "27018"))
    uri = f"mongodb://127.0.0.1:{port}/?replicaSet=rs0&directConnection=true"
    settings = Settings(mongodb_uri=SecretStr(uri), mongodb_database=name)
    with patch("relayflow.main.get_settings", return_value=settings):
        app = create_app()
        with TestClient(app) as client:
            mongo: MongoDB = app.state.mongodb
            portal = client.portal
            assert portal is not None
            try:
                _, first = portal.call(provision, mongo, "Alpha")
                _, second = portal.call(provision, mongo, "Beta")
                a = {"Authorization": "Bearer " + first.token}
                b = {"Authorization": "Bearer " + second.token}
                body = {
                    "url": "https://example.com/hook",
                    "event_types": ["order.paid"],
                }
                created = client.post("/v1/endpoints", json=body, headers=a)
                assert created.status_code == 201
                path = "/v1/endpoints/" + created.json()["endpoint_id"]
                assert client.get(path, headers=b).status_code == 404
                assert client.put(path, headers=b, json=body).status_code == 404
                assert client.delete(path, headers=b).status_code == 404
                assert client.get(path, headers=a).json() == created.json()
                changed = {**body, "event_types": ["order.cancelled"]}
                updated = client.put(path, headers=a, json=changed)
                assert updated.status_code == 200
                assert updated.json()["event_types"] == changed["event_types"]
                assert client.delete(path, headers=a).status_code == 204
                assert client.delete(path, headers=a).status_code == 204
                assert client.put(path, headers=a, json=body).status_code == 404
                assert client.get(path, headers=a).json()["active"] is False
            finally:
                portal.call(mongo.client.drop_database, name)
