"""Exercise the ingestion API on an isolated local replica-set database."""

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
def test_subscription_snapshot() -> None:
    name = "rf_test_" + uuid4().hex
    port = int(os.getenv("RELAYFLOW_TEST_PORT", "27018"))
    uri = f"mongodb://127.0.0.1:{port}/?replicaSet=rs0&directConnection=true"
    config = Settings(mongodb_uri=SecretStr(uri), mongodb_database=name)
    with patch("relayflow.main.get_settings", return_value=config):
        app = create_app()
        with TestClient(app) as http:
            mongo: MongoDB = app.state.mongodb
            portal = http.portal
            assert portal is not None
            try:
                a, key = portal.call(provision, mongo, "Alpha")
                b, other = portal.call(provision, mongo, "Beta")
                rows = [
                    {
                        "_id": str(i),
                        "tenant_id": owner,
                        "event_types": [event],
                        "active": active,
                    }
                    for i, (owner, event, active) in enumerate(
                        [
                            (a.tenant_id, "order.paid", True),
                            (a.tenant_id, "order.paid", False),
                            (a.tenant_id, "user.created", True),
                            (b.tenant_id, "order.paid", True),
                        ]
                    )
                ]
                portal.call(mongo.database.endpoints.insert_many, rows)
                headers = {"Authorization": "Bearer " + key.token}
                body = {"type": "order.paid", "data": {"nested": [1, False, "ok"]}}
                res = http.post("/v1/events", json=body, headers=headers)
                assert res.status_code == 202 and res.json()["matched_count"] == 1
                row = portal.call(
                    mongo.database.events.find_one, {"_id": res.json()["event_id"]}
                )
                assert row and row["endpoint_ids"] == ["0"]
                outbox = portal.call(
                    mongo.database.outbox.find_one, {"_id": res.json()["event_id"]}
                )
                assert outbox is not None
                assert outbox["event_id"] == res.json()["event_id"]
                assert outbox["tenant_id"] == a.tenant_id
                assert outbox["status"] == "pending"
                assert outbox["attempts"] == 0
                url = res.headers["location"]
                assert http.get(url, headers=headers).json()["data"] == body["data"]
                assert (
                    http.get(
                        url, headers={"Authorization": "Bearer " + other.token}
                    ).status_code
                    == 404
                )
            finally:
                portal.call(mongo.client.drop_database, name)
