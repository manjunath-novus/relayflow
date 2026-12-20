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
