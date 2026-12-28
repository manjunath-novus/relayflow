"""Durable work for each endpoint in an event's subscription snapshot."""

import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from pymongo import IndexModel, ReturnDocument, UpdateOne
from pymongo.write_concern import WriteConcern

from relayflow.core.deliveries import (
    AttemptHistory,
    AttemptView,
    Claim,
    DeliveryPage,
    DeliveryView,
    Outcome,
)
from relayflow.core.endpoints import EndpointConfig
from relayflow.core.retries import RetryPolicy, retryable
from relayflow.core.signatures import SigningKeys
from relayflow.core.telemetry import emit
from relayflow.db.mongodb import MongoDB


class DeliveryStore:
    def __init__(
        self,
        mongo: MongoDB,
        policy: RetryPolicy | None = None,
        signing_keys: SigningKeys | None = None,
    ) -> None:
        self.policy = policy or RetryPolicy()
        self.signing_keys = signing_keys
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
                IndexModel(
                    [("attempts", 1), ("available_at", 1)],
                    name="delivery_attempt_budget",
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
                            "replay_count": 0,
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
        due = {
            "available_at": {"$lte": now},
            "status": {"$in": ["pending", "sending", "retrying"]},
        }
        # An expired last lease (or a lowered budget) must never cause another POST.
        exhausted = await self.jobs.update_one(
            {**due, "attempts": {"$gte": self.policy.max_attempts}},
            {
                "$set": {
                    "status": "failed",
                    "reason": "attempt_limit",
                    "exhausted": True,
                    "http_status": None,
                    "finished_at": now,
                },
                "$unset": {"lease_token": "", "available_at": ""},
            },
        )
        if exhausted.matched_count == 1:
            emit(
                "delivery",
                "attempt_limit",
                {
                    "DeliveryTerminalFailureCount": (1, "Count"),
                    "DeliveryAttemptLimitCount": (1, "Count"),
                },
            )
        row = await self.jobs.find_one_and_update(
            {**due, "attempts": {"$lt": self.policy.max_attempts}},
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
            row["_id"],
            row["tenant_id"],
            row["event_id"],
            row["endpoint_id"],
            token,
            row["attempts"],
            row["started_at"],
            row.get("replay_count", 0),
        )

    async def load(self, job: Claim) -> tuple[EndpointConfig, bytes, bytes] | None:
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
        if not endpoint or self.signing_keys is None or "signing_salt" not in endpoint:
            return None
        config = EndpointConfig.model_validate(
            {"url": endpoint["url"], "event_types": endpoint["event_types"]}
        )
        payload = {
            "event_id": job.event_id,
            "type": event["event_type"],
            "data": event["data"],
        }
        return (
            config,
            json.dumps(
                payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            ).encode("utf-8"),
            self.signing_keys.derive(job.endpoint_id, endpoint["signing_salt"]),
        )

    async def finish(self, job: Claim, outcome: Outcome) -> bool:
        now = datetime.now(UTC)
        fields: dict[str, Any] = {**asdict(outcome), "finished_at": now}
        entry = {
            **fields,
            "attempt": job.attempt,
            "replay_count": job.replay_count,
            "started_at": job.started_at,
        }
        unset = {"lease_token": ""}
        transient = retryable(outcome)
        if transient and job.attempt < self.policy.max_attempts:
            due = now + timedelta(seconds=self.policy.delay(job.attempt))
            fields.update(status="retrying", available_at=due, finished_at=None)
            entry["next_retry_at"] = due
        else:
            fields["exhausted"] = transient
            unset["available_at"] = ""
        result = await self.jobs.update_one(
            {
                "_id": job.delivery_id,
                "tenant_id": job.tenant_id,
                "status": "sending",
                "lease_token": job.token,
            },
            {
                "$set": fields,
                "$unset": unset,
                "$push": {"history": entry},
            },
        )
        if result.matched_count != 1:
            return False
        elapsed_ms = max(
            0.0, (now - job.started_at.replace(tzinfo=UTC)).total_seconds() * 1000
        )
        emit(
            "delivery",
            "attempt_finished",
            {
                "DeliveryAttemptCount": (1, "Count"),
                "DeliverySucceededCount": (int(outcome.status == "delivered"), "Count"),
                "DeliveryFailedAttemptCount": (
                    int(outcome.status == "failed"),
                    "Count",
                ),
                "DeliverySkippedCount": (int(outcome.status == "skipped"), "Count"),
                "DeliveryRetryScheduledCount": (
                    int(fields["status"] == "retrying"),
                    "Count",
                ),
                "DeliveryTerminalFailureCount": (
                    int(fields["status"] == "failed"),
                    "Count",
                ),
                "DeliveryAttemptLatencyMs": (elapsed_ms, "Milliseconds"),
            },
            delivery_id=job.delivery_id,
            attempt=job.attempt,
            replay_count=job.replay_count,
            status=fields["status"],
            http_status=outcome.http_status,
            reason=outcome.reason,
        )
        return True

    async def replay(
        self, tenant_id: str, event_id: str, delivery_id: str
    ) -> int | None:
        """Reset one failed owned delivery; return its new replay count.

        The status predicate makes concurrent replay requests atomic: exactly one
        request can move a failed delivery back to pending.
        """
        if not await self.db.events.find_one(
            {"_id": event_id, "tenant_id": tenant_id}, {"_id": 1}
        ):
            return None
        scope = {
            "_id": delivery_id,
            "tenant_id": tenant_id,
            "event_id": event_id,
        }
        updated = await self.jobs.find_one_and_update(
            {**scope, "status": "failed"},
            {
                "$set": {
                    "status": "pending",
                    "attempts": 0,
                    "available_at": datetime.now(UTC),
                },
                "$inc": {"replay_count": 1},
                "$unset": {
                    "reason": "",
                    "http_status": "",
                    "finished_at": "",
                    "exhausted": "",
                    "lease_token": "",
                },
            },
            return_document=ReturnDocument.AFTER,
            projection={"replay_count": 1},
        )
        if updated is not None:
            return int(updated["replay_count"])
        existing = await self.jobs.find_one(scope, {"_id": 1})
        if existing is None:
            return None
        raise DeliveryNotReplayable

    async def page(
        self,
        tenant_id: str,
        event_id: str,
        cursor: str | None,
        limit: int,
        *,
        exhausted_only: bool = False,
    ) -> DeliveryPage | None:
        if not await self.db.events.find_one(
            {"tenant_id": tenant_id, "_id": event_id}, {"_id": 1}
        ):
            return None
        query: dict[str, Any] = {"tenant_id": tenant_id, "event_id": event_id}
        if exhausted_only:
            query["exhausted"] = True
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
            if row["status"] == "retrying":
                row["next_retry_at"] = row["available_at"].replace(tzinfo=UTC)
            if row.get("finished_at"):
                row["finished_at"] = row["finished_at"].replace(tzinfo=UTC)
            views.append(
                DeliveryView.model_validate({**row, "delivery_id": row["_id"]})
            )
        return DeliveryPage(
            items=views,
            next_cursor=rows[limit - 1]["_id"] if len(rows) > limit else None,
        )

    async def history(
        self, tenant_id: str, event_id: str, delivery_id: str
    ) -> AttemptHistory | None:
        row = await self.jobs.find_one(
            {"tenant_id": tenant_id, "event_id": event_id, "_id": delivery_id},
            {"history": 1, "attempts": 1, "exhausted": 1},
        )
        if not row:
            return None
        items = []
        for entry in row.get("history", []):
            for field in ("started_at", "finished_at", "next_retry_at"):
                if entry.get(field) is not None:
                    entry[field] = entry[field].replace(tzinfo=UTC)
            items.append(AttemptView.model_validate(entry))
        return AttemptHistory(
            delivery_id=delivery_id,
            attempts=row["attempts"],
            exhausted=row.get("exhausted", False),
            items=items,
        )


class DeliveryNotReplayable(Exception):
    """The owned delivery exists but is not currently in the failed state."""
