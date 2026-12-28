"""Shared fixed-window admission control for authenticated tenant writes."""

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from pymongo.write_concern import WriteConcern

from relayflow.db.mongodb import MongoDB

WINDOW_SECONDS = 60


@dataclass(frozen=True)
class Admission:
    allowed: bool
    retry_after: int


class TenantRateLimit:
    def __init__(self, mongo: MongoDB, limit: int) -> None:
        self.mongo = mongo
        self.limit = limit
        self.collection = mongo.database.rate_limits.with_options(
            write_concern=WriteConcern(w="majority")
        )

    async def admit(self, tenant_id: str, *, now: datetime | None = None) -> Admission:
        await self.mongo.ensure_rate_limit_index()
        now = now or datetime.now(UTC)
        bucket = math.floor(now.timestamp() / WINDOW_SECONDS)
        end = datetime.fromtimestamp((bucket + 1) * WINDOW_SECONDS, UTC)
        key = {"_id": f"{tenant_id}:{bucket}"}
        update = {
            "$inc": {"count": 1},
            "$setOnInsert": {"expires_at": end + timedelta(minutes=2)},
        }
        # The unique _id makes the bucket shared by every API replica.
        # A concurrent first insert can lose the upsert race.
        try:
            row = await self.collection.find_one_and_update(
                key, update, upsert=True, return_document=ReturnDocument.AFTER
            )
        except DuplicateKeyError:
            row = await self.collection.find_one_and_update(
                key, update, return_document=ReturnDocument.AFTER
            )
        if row is None:
            # An unexpected disappearance cannot grant an uncounted admission.
            return Admission(False, max(1, math.ceil((end - now).total_seconds())))
        return Admission(
            int(row["count"]) <= self.limit,
            max(1, math.ceil((end - now).total_seconds())),
        )
