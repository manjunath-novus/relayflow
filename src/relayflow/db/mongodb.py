"""Asynchronous MongoDB connection management."""

from typing import Any

from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError

from relayflow.core.config import Settings


class MongoDB:
    """Manage the MongoDB client and database connectivity."""

    def __init__(self, settings: Settings) -> None:
        self.client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(
            settings.mongodb_uri.get_secret_value(),
            appname=settings.app_name,
            maxPoolSize=settings.mongodb_max_pool_size,
            serverSelectionTimeoutMS=settings.mongodb_timeout_ms,
            connectTimeoutMS=settings.mongodb_timeout_ms,
            timeoutMS=settings.mongodb_timeout_ms,
            connect=False,
        )

        self.database = self.client[settings.mongodb_database]

        self._event_index_ready = False
        self._rate_index_ready = False

    async def ensure_event_index(self) -> str:
        """Fail closed on the first keyed write if uniqueness cannot be enforced."""
        name = "tenant_event_idempotency"
        if not self._event_index_ready:
            await self.database.events.create_index(
                [("tenant_id", 1), ("idempotency_key", 1)],
                unique=True,
                partialFilterExpression={"idempotency_key": {"$type": "string"}},
                name=name,
            )
            self._event_index_ready = True
        return name

    async def ensure_rate_limit_index(self) -> str:
        name = "rate_limit_expiry"
        if not self._rate_index_ready:
            await self.database.rate_limits.create_index(
                "expires_at", expireAfterSeconds=0, name=name
            )
            self._rate_index_ready = True
        return name

    async def ping(self) -> bool:
        """Check whether MongoDB is reachable."""
        try:
            await self.client.admin.command("ping")
        except PyMongoError:
            return False

        return True

    async def close(self) -> None:
        """Release MongoDB connections and background resources."""
        await self.client.close()
