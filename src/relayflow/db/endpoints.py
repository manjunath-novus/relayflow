"""Tenant-scoped webhook endpoint persistence."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pymongo import ReturnDocument

from relayflow.core.endpoints import (
    Endpoint,
    EndpointConfig,
    EndpointCreated,
    EndpointPage,
    SigningSecret,
)
from relayflow.core.signatures import SigningKeys, SigningKeyUnavailable
from relayflow.db.mongodb import MongoDB


def _public(doc: dict[str, Any]) -> Endpoint:
    # PyMongo returns naive UTC datetimes with its default codec.
    created: datetime = doc["created_at"]
    return Endpoint.model_validate(
        {
            "endpoint_id": doc["_id"],
            "url": doc["url"],
            "event_types": doc["event_types"],
            "active": doc["active"],
            "created_at": created.replace(tzinfo=UTC)
            if created.tzinfo is None
            else created,
        }
    )


class EndpointStore:
    def __init__(
        self, mongo: MongoDB, tenant_id: str, signing_keys: SigningKeys | None = None
    ) -> None:
        self.collection = mongo.database.endpoints
        self.tenant_id = tenant_id
        self.signing_keys = signing_keys

    def _scope(self, endpoint_id: str) -> dict[str, str]:
        return {"_id": endpoint_id, "tenant_id": self.tenant_id}

    async def create(self, config: EndpointConfig) -> EndpointCreated:
        if self.signing_keys is None:
            raise SigningKeyUnavailable
        now = datetime.now(UTC)
        endpoint_id = "ep_" + uuid4().hex
        salt, _, secret = self.signing_keys.create(endpoint_id)
        doc: dict[str, Any] = {
            **config.model_dump(mode="json"),
            **self._scope(endpoint_id),
            "active": True,
            "revision": uuid4().hex,
            "signing_salt": salt,
            "created_at": now.replace(microsecond=now.microsecond // 1000 * 1000),
        }
        await self.collection.insert_one(doc)
        return EndpointCreated(**_public(doc).model_dump(), signing_secret=secret)

    async def rotate_secret(self, endpoint_id: str) -> SigningSecret | None:
        if self.signing_keys is None:
            raise SigningKeyUnavailable
        salt, _, secret = self.signing_keys.create(endpoint_id)
        doc = await self.collection.find_one_and_update(
            {**self._scope(endpoint_id), "active": True},
            {"$set": {"signing_salt": salt, "revision": uuid4().hex}},
            return_document=ReturnDocument.AFTER,
            projection={"_id": 1},
        )
        if doc is None:
            return None
        return SigningSecret(endpoint_id=endpoint_id, signing_secret=secret)

    async def get(self, endpoint_id: str) -> Endpoint | None:
        doc = await self.collection.find_one(self._scope(endpoint_id))
        return _public(doc) if doc else None

    async def replace(
        self, endpoint_id: str, config: EndpointConfig
    ) -> Endpoint | None:
        doc = await self.collection.find_one_and_update(
            {**self._scope(endpoint_id), "active": True},
            {"$set": {**config.model_dump(mode="json"), "revision": uuid4().hex}},
            return_document=ReturnDocument.AFTER,
        )
        return _public(doc) if doc else None

    async def deactivate(self, endpoint_id: str) -> bool:
        result = await self.collection.update_one(
            self._scope(endpoint_id), {"$set": {"active": False}}
        )
        return bool(result.matched_count)

    async def page(
        self, limit: int, cursor: str | None, event_type: str | None, active: bool
    ) -> EndpointPage:
        query: dict[str, Any] = {"tenant_id": self.tenant_id, "active": active}
        if event_type is not None:
            query["event_types"] = event_type
        if cursor is not None:
            query["_id"] = {"$gt": cursor}
        rows = (
            await self.collection.find(query).sort("_id", 1).limit(limit + 1).to_list()
        )
        items = [_public(row) for row in rows[:limit]]
        return EndpointPage(
            items=items,
            next_cursor=items[-1].endpoint_id if len(rows) > limit else None,
        )
