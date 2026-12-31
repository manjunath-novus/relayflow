"""Verify feed isolation, bounded reads and job counts on a disposable database."""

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


def test_event_feed_requires_a_tenant() -> None:
    with TestClient(create_app()) as http:
        assert http.get("/v1/events").status_code == 401


@pytest.mark.skipif(
    os.getenv("RELAYFLOW_TEST_MONGO") != "1", reason="local MongoDB opt-in"
)
def test_event_feed() -> None:
    port = int(os.getenv("RELAYFLOW_TEST_PORT", "27018"))
    uri = f"mongodb://127.0.0.1:{port}/?replicaSet=rs0&directConnection=true"
    config = Settings(
        mongodb_uri=SecretStr(uri), mongodb_database="rf_test_" + uuid4().hex
    )
    with (
        patch("relayflow.main.get_settings", return_value=config),
        TestClient(app := create_app()) as http,
    ):
        mongo: MongoDB = app.state.mongodb
        portal = http.portal
        assert portal is not None
        try:
            assert "tenant_recent_events" in portal.call(ensure_indexes, mongo)
            owner, key = portal.call(provision, mongo, "Alpha")
            other, key2 = portal.call(provision, mongo, "Beta")
            auth = {"Authorization": "Bearer " + key.token}
            second = {"Authorization": "Bearer " + key2.token}
            path = "/v1/events"
            assert http.get(path, headers=auth).json() == []
            for limit in (0, 101):
                assert (
                    http.get(path + "?limit=" + str(limit), headers=auth).status_code
                    == 422
                )
            body = {"type": "order.paid", "data": {"private": "payload"}}
            portal.call(
                mongo.database.endpoints.insert_many,
                [
                    {
                        "tenant_id": owner.tenant_id,
                        "_id": str(i),
                        "event_types": [body["type"]],
                        "active": True,
                    }
                    for i in range(3)
                ],
            )
            for headers in (auth, second, auth):
                assert http.post(path, json=body, headers=headers).status_code == 202
            response = http.get(path, headers=auth)
            assert response.headers["cache-control"] == "no-store"
            first, last = response.json()
            assert (first["created_at"], first["event_id"]) > (
                last["created_at"],
                last["event_id"],
            )
            assert set(first) == {
                "event_id",
                "status",
                "created_at",
                "type",
                "matched_count",
                "deliveries",
            }
            assert first["matched_count"] == 3 and first["deliveries"] == {}
            portal.call(
                mongo.database.deliveries.insert_many,
                [
                    {
                        "event_id": first["event_id"],
                        "tenant_id": tenant,
                        "status": state,
                    }
                    for tenant, state in [
                        (owner.tenant_id, "failed"),
                        (owner.tenant_id, "delivered"),
                        (owner.tenant_id, "delivered"),
                        (other.tenant_id, "failed"),
                    ]
                ],
            )
            first["deliveries"] = {"failed": 1, "delivered": 2}
            assert http.get(path + "?limit=1", headers=auth).json() == [first]
            (beta,) = http.get(path, headers=second).json()
            assert beta["matched_count"] == 0 and beta["deliveries"] == {}
        finally:
            portal.call(mongo.client.drop_database, config.mongodb_database)
