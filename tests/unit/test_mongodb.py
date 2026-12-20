"""Unit tests for MongoDB connection management."""

from unittest.mock import AsyncMock, patch

import pytest
from pymongo.errors import ServerSelectionTimeoutError

from relayflow.core.config import Settings
from relayflow.db.mongodb import MongoDB


@pytest.mark.asyncio
async def test_mongodb_ping_success() -> None:
    """Return true when MongoDB responds successfully."""
    with patch("relayflow.db.mongodb.AsyncMongoClient") as client:
        command = AsyncMock(return_value={"ok": 1})
        client.return_value.admin.command = command

        mongodb = MongoDB(Settings())

        assert await mongodb.ping() is True

        command.assert_awaited_once_with("ping")


@pytest.mark.asyncio
async def test_mongodb_ping_failure() -> None:
    """Return false when database selection times out."""
    with patch("relayflow.db.mongodb.AsyncMongoClient") as client:
        client.return_value.admin.command = AsyncMock(
            side_effect=ServerSelectionTimeoutError("Database unavailable")
        )

        mongodb = MongoDB(Settings())

        assert await mongodb.ping() is False


@pytest.mark.asyncio
async def test_mongodb_close() -> None:
    """Release database resources during shutdown."""
    with patch("relayflow.db.mongodb.AsyncMongoClient") as client:
        close = AsyncMock()
        client.return_value.close = close

        mongodb = MongoDB(Settings())

        await mongodb.close()

        close.assert_awaited_once()
