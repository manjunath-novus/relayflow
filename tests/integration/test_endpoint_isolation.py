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
from relayflow.indexes import ensure_indexes
from relayflow.main import create_app


@pytest.mark.skipif(
    os.getenv("RELAYFLOW_TEST_MONGO") != "1", reason="local MongoDB opt-in"
)
def test_endpoint_lifecycle() -> None:
    name = "rf_test_" + uuid4().hex
    port = int(os.getenv("RELAYFLOW_TEST_PORT", "27018"))
    uri = f"mongodb://127.0.0.1:{port}/?replicaSet=rs0&directConnection=true"
    settings = Settings(
        mongodb_uri=SecretStr(uri),
        mongodb_database=name,
        webhook_master_key=SecretStr("integration-master-key-01234567890123456789"),
    )
    with (
        patch("relayflow.main.get_settings", return_value=settings),
        patch("relayflow.core.destinations.resolve", return_value={"1.1.1.1"}),
    ):
        app = create_app()
        with TestClient(app) as client:
            mongo: MongoDB = app.state.mongodb
            portal = client.portal
            assert portal is not None
            try:
                indexes = portal.call(ensure_indexes, mongo)
                assert set(indexes) == {
                    "tenant_endpoint_page",
                    "tenant_event_page",
                    "outbox_pending_schedule",
                    "tenant_recent_events",
                }
                assert portal.call(ensure_indexes, mongo) == indexes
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
                assert created.json()["signing_secret"].startswith("whsec_")
                path = "/v1/endpoints/" + created.json()["endpoint_id"]
                assert client.get(path, headers=b).status_code == 404
                assert client.put(path, headers=b, json=body).status_code == 404
                assert client.delete(path, headers=b).status_code == 404
                read = client.get(path, headers=a).json()
                assert "signing_secret" not in read
                assert read["endpoint_id"] == created.json()["endpoint_id"]
                changed = {**body, "event_types": ["order.cancelled"]}
                updated = client.put(path, headers=a, json=changed)
                assert updated.status_code == 200
                assert updated.json()["event_types"] == changed["event_types"]
                assert client.delete(path, headers=a).status_code == 204
                assert client.delete(path, headers=a).status_code == 204
                assert client.put(path, headers=a, json=body).status_code == 404
                assert client.get(path, headers=a).json()["active"] is False
                url = "/v1/endpoints"
                assert client.get(url, headers=a).json()["items"] == []
                removed = client.get(url + "?active=false", headers=a).json()["items"]
                assert [r["endpoint_id"] for r in removed] == [
                    created.json()["endpoint_id"]
                ]
                ids = []
                for _ in range(3):
                    res = client.post(url, headers=a, json=body)
                    assert res.status_code == 201
                    ids.append(res.json()["endpoint_id"])
                assert client.post(url, headers=b, json=body).status_code == 201
                assert client.post(url, headers=a, json=changed).status_code == 201
                query = url + "?limit=2&event_type=order.paid"
                page1 = client.get(query, headers=a).json()
                cursor = page1["next_cursor"]
                assert cursor == sorted(ids)[1]
                page2 = client.get(query + "&cursor=" + cursor, headers=a).json()
                assert page2["next_cursor"] is None
                assert [
                    r["endpoint_id"] for r in page1["items"] + page2["items"]
                ] == sorted(ids)
                foreign = client.get(query + "&cursor=" + cursor, headers=b).json()
                assert all(r["endpoint_id"] not in ids for r in foreign["items"])
                assert len(client.get(url, headers=b).json()["items"]) == 1
            finally:
                portal.call(mongo.client.drop_database, name)
