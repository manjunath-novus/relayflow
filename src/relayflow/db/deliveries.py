"""Durable work for each endpoint in an event's subscription snapshot."""

import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from pymongo import IndexModel, ReturnDocument, UpdateOne
from pymongo.write_concern import WriteConcern

from relayflow.core.deliveries import Claim, DeliveryPage, DeliveryView, Outcome
from relayflow.core.endpoints import EndpointConfig
from relayflow.db.mongodb import MongoDB


class DeliveryStore:
    def __init__(self, mongo: MongoDB) -> None:
        self.db = mongo.database
        self.jobs = self.db.deliveries.with_options(
            write_concern=WriteConcern(w="majority")
        )

    async def ensure_indexes(self) -> list[str]:
        return await self.jobs.create_indexes(
            [
                IndexModel(
                    [("tenant_id", 1), ("event_id", 1), ("_id", 1)],
                    name="tenant_event_deliveries",
                ),
                IndexModel(
                    [("available_at", 1), ("_id", 1)],
                    name="deliveries_due",
                    partialFilterExpression={"available_at": {"$exists": True}},
                ),
            ]
        )

    async def schedule(self, event_id: str) -> bool:
        """Read only trusted routing fields. Repeating a partial bulk write is safe."""
        event = await self.db.events.find_one(
            {"_id": event_id}, {"tenant_id": 1, "endpoint_ids": 1}
        )
        if event is None:
            return False
        now = datetime.now(UTC)
        writes: list[UpdateOne] = []
        for endpoint_id in event["endpoint_ids"]:
            delivery_id = f"dlv_{event_id}_{endpoint_id}"
            writes.append(
                UpdateOne(
                    {"_id": delivery_id},
                    {
                        "$setOnInsert": {
                            "tenant_id": event["tenant_id"],
                            "event_id": event_id,
                            "endpoint_id": endpoint_id,
                            "status": "pending",
                            "attempts": 0,
                            "created_at": now,
                            "available_at": now,
                        }
                    },
                    upsert=True,
                )
            )
        if writes:
            await self.jobs.bulk_write(writes, ordered=False)
        return True

    async def claim(self) -> Claim | None:
        now = datetime.now(UTC)
        token = uuid4().hex
        row = await self.jobs.find_one_and_update(
            {"available_at": {"$lte": now}, "status": {"$in": ["pending", "sending"]}},
            {
                "$inc": {"attempts": 1},
                "$set": {
                    "status": "sending",
                    "lease_token": token,
                    "available_at": now + timedelta(seconds=30),
                    "started_at": now,
                },
            },
            sort=[("available_at", 1), ("_id", 1)],
            return_document=ReturnDocument.AFTER,
        )
        if row is None:
            return None
        return Claim(
            row["_id"], row["tenant_id"], row["event_id"], row["endpoint_id"], token
        )

    async def load(self, job: Claim) -> tuple[EndpointConfig, bytes] | None:
        event = await self.db.events.find_one(
            {
                "_id": job.event_id,
                "tenant_id": job.tenant_id,
                "endpoint_ids": job.endpoint_id,
            }
        )
        if not event or "endpoint_revisions" not in event:
            return None
        endpoint = await self.db.endpoints.find_one(
            {
                "_id": job.endpoint_id,
                "tenant_id": job.tenant_id,
                "active": True,
                "event_types": event["event_type"],
                "revision": event["endpoint_revisions"].get(job.endpoint_id),
            }
        )
        if not endpoint:
            return None
        config = EndpointConfig.model_validate(
            {"url": endpoint["url"], "event_types": endpoint["event_types"]}
        )
        payload = {
            "event_id": job.event_id,
            "type": event["event_type"],
            "data": event["data"],
        }
        return config, json.dumps(
            payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")

    async def finish(self, job: Claim, outcome: Outcome) -> bool:
        fields = {**asdict(outcome), "finished_at": datetime.now(UTC)}
        result = await self.jobs.update_one(
            {
                "_id": job.delivery_id,
                "tenant_id": job.tenant_id,
                "status": "sending",
                "lease_token": job.token,
            },
            {
                "$set": fields,
                "$unset": {"available_at": "", "lease_token": ""},
                "$push": {"history": fields},
            },
        )
        return result.matched_count == 1

    async def page(
        self, tenant_id: str, event_id: str, cursor: str | None, limit: int
    ) -> DeliveryPage | None:
        if not await self.db.events.find_one(
            {"tenant_id": tenant_id, "_id": event_id}, {"_id": 1}
        ):
            return None
        query: dict[str, Any] = {"tenant_id": tenant_id, "event_id": event_id}
        if cursor:
            query["_id"] = {"$gt": cursor}
        rows = (
            await self.jobs.find(query, {"history": 0, "lease_token": 0})
            .sort("_id", 1)
            .limit(limit + 1)
            .to_list()
        )
        views = []
        for row in rows[:limit]:
            if row.get("finished_at"):
                row["finished_at"] = row["finished_at"].replace(tzinfo=UTC)
            views.append(
                DeliveryView.model_validate({**row, "delivery_id": row["_id"]})
            )
        return DeliveryPage(
            items=views,
            next_cursor=rows[limit - 1]["_id"] if len(rows) > limit else None,
        )
