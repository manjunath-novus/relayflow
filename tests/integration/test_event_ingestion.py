"""Exercise the ingestion API on an isolated local replica-set database."""

import asyncio
import os
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import HttpUrl, SecretStr

from relayflow.core.config import Settings
from relayflow.core.deliveries import Outcome
from relayflow.core.endpoints import EndpointConfig
from relayflow.core.events import EventInput
from relayflow.core.signatures import SigningKeys
from relayflow.db.deliveries import DeliveryStore
from relayflow.db.endpoints import EndpointStore
from relayflow.db.events import EventStore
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
                jobs = DeliveryStore(mongo)
                path = url + "/deliveries"
                assert http.get(path, headers=headers).json()["items"] == []
                assert portal.call(jobs.schedule, row["_id"])
                claim = portal.call(jobs.claim)
                assert claim
                second = {**rows[0], "_id": "10"}
                portal.call(mongo.database.endpoints.insert_one, second)
                again = http.post("/v1/events", json=body, headers=headers)
                assert portal.call(jobs.schedule, again.json()["event_id"])
                page_url = again.headers["location"] + "/deliveries?limit=1"
                page = http.get(page_url, headers=headers).json()
                assert len(page["items"]) == 1 and page["next_cursor"]
                last = http.get(
                    page_url + "&cursor=" + page["next_cursor"], headers=headers
                ).json()
                assert last["next_cursor"] is None and len(last["items"]) == 1
                assert last["items"] != page["items"]
                reply = http.get(path, headers=headers)
                assert reply.headers["cache-control"] == "no-store"
                assert claim.token not in reply.text
                assert "tenant_id" not in reply.text
                assert reply.json()["items"][0]["status"] == "sending"
                assert (
                    http.get(
                        path, headers={"Authorization": "Bearer " + other.token}
                    ).status_code
                    == 404
                )
                assert http.get(path + "?limit=0", headers=headers).status_code == 422
                assert portal.call(jobs.finish, claim, Outcome("delivered", 204))
                result = http.get(path, headers=headers).json()["items"][0]
                assert result["status"] == "delivered" and result["http_status"] == 204
                attempt_path = path + "/" + claim.delivery_id + "/attempts"
                history = http.get(attempt_path, headers=headers)
                assert history.headers["cache-control"] == "no-store"
                assert (
                    claim.token not in history.text and "tenant_id" not in history.text
                )
                [entry] = history.json()["items"]
                assert entry["http_status"] == 204 and entry["attempt"] == 1
                assert entry["started_at"].endswith("Z") and entry[
                    "finished_at"
                ].endswith("Z")
                assert http.get(attempt_path).status_code == 401
                assert (
                    http.get(
                        attempt_path, headers={"Authorization": "Bearer " + other.token}
                    ).status_code
                    == 404
                )
                wrong_event = (
                    again.headers["location"]
                    + "/deliveries/"
                    + claim.delivery_id
                    + "/attempts"
                )
                assert http.get(wrong_event, headers=headers).status_code == 404
                assert (
                    http.get(path + "?exhausted_only=true", headers=headers).json()[
                        "items"
                    ]
                    == []
                )
            finally:
                portal.call(mongo.client.drop_database, name)


@pytest.mark.skipif(
    os.getenv("RELAYFLOW_TEST_MONGO") != "1", reason="local MongoDB opt-in"
)
@pytest.mark.asyncio
async def test_claim_recovery_and_destination_changes() -> None:
    name = "rf_test_" + uuid4().hex
    port = int(os.getenv("RELAYFLOW_TEST_PORT", "27018"))
    uri = f"mongodb://127.0.0.1:{port}/?replicaSet=rs0&directConnection=true"
    mongo = MongoDB(Settings(mongodb_uri=SecretStr(uri), mongodb_database=name))
    try:
        keys = SigningKeys(SecretStr("integration-master-key-01234567890123456789"))
        jobs = DeliveryStore(mongo, signing_keys=keys)
        await jobs.ensure_indexes()
        endpoints = EndpointStore(mongo, "alpha", keys)
        events = EventStore(mongo, "alpha")
        config = EndpointConfig(
            url=HttpUrl("https://example.com/old"), event_types=["order.paid"]
        )
        ep = await endpoints.create(config)
        event = EventInput(type="order.paid", data={})
        event_id = (await events.publish(event)).event_id
        assert await jobs.schedule(event_id)
        claims = await asyncio.gather(*(jobs.claim() for _ in range(5)))
        [old] = [job for job in claims if job]
        assert await jobs.load(old)
        old_doc = await mongo.database.endpoints.find_one({"_id": ep.endpoint_id})
        assert old_doc is not None
        old_revision = old_doc["revision"]
        old_salt = old_doc["signing_salt"]
        old_key = keys.derive(ep.endpoint_id, old_salt)
        rotated = await endpoints.rotate_secret(ep.endpoint_id)
        assert rotated and rotated.signing_secret.startswith("whsec_")
        new_doc = await mongo.database.endpoints.find_one({"_id": ep.endpoint_id})
        assert new_doc is not None
        assert new_doc["revision"] != old_revision
        assert keys.derive(ep.endpoint_id, new_doc["signing_salt"]) != old_key
        assert await jobs.load(old) is None
        await mongo.database.events.update_one(
            {"_id": old.event_id}, {"$unset": {"endpoint_revisions": ""}}
        )
        assert await jobs.load(old) is None
        await mongo.database.events.update_one(
            {"_id": old.event_id}, {"$set": {"endpoint_revisions": {}}}
        )
        await jobs.jobs.update_one(
            {"_id": old.delivery_id},
            {"$set": {"available_at": datetime(2000, 1, 1, tzinfo=UTC)}},
        )
        new = await jobs.claim()
        assert new and new.delivery_id == old.delivery_id and new.token != old.token
        assert not await jobs.finish(old, Outcome("delivered", 200))
        changed = EndpointConfig(
            url=HttpUrl("https://example.com/new"), event_types=["order.paid"]
        )
        assert await endpoints.replace(ep.endpoint_id, changed)
        assert await jobs.load(new) is None
        assert await jobs.finish(new, Outcome("skipped", reason="inactive_or_changed"))
        assert await jobs.schedule((await events.publish(event)).event_id)
        fresh = await jobs.claim()
        assert fresh and await jobs.load(fresh)
        assert await endpoints.deactivate(ep.endpoint_id)
        assert await jobs.load(fresh) is None
    finally:
        try:
            await mongo.client.drop_database(name)
        finally:
            await mongo.close()
