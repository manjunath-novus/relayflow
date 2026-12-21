"""Tenant provisioning and credential lookups."""

import secrets
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel
from pymongo.asynchronous.client_session import AsyncClientSession

from relayflow.core.keys import IssuedKey, digest, identifier, issue_key
from relayflow.db.mongodb import MongoDB


class Identity(BaseModel):
    tenant_id: str
    name: str
    key_id: str


async def provision(mongo: MongoDB, name: str) -> tuple[Identity, IssuedKey]:
    name = name.strip()
    if not 1 <= len(name) <= 80 or not name.isprintable():
        raise ValueError("Use 1 to 80 printable characters for the tenant name.")
    key = issue_key()
    identity = Identity(tenant_id=uuid4().hex, name=name, key_id=key.key_id)
    now = datetime.now(UTC)
    db = mongo.database

    async def insert(session: AsyncClientSession) -> None:
        await db.tenants.insert_one(
            {
                "_id": identity.tenant_id,
                "name": name,
                "active": True,
                "created_at": now,
            },
            session=session,
        )
        await db.api_keys.insert_one(
            {
                "_id": key.key_id,
                "tenant_id": identity.tenant_id,
                "digest": digest(key.token),
                "active": True,
                "created_at": now,
            },
            session=session,
        )

    async with mongo.client.start_session() as session:
        await session.with_transaction(insert)
    return identity, key


async def authenticate(mongo: MongoDB, token: str) -> Identity | None:
    key_id = identifier(token)
    if key_id is None:
        return None
    db = mongo.database
    key = await db.api_keys.find_one({"_id": key_id, "active": True})
    if not key or not secrets.compare_digest(digest(token), key["digest"]):
        return None
    tenant = await db.tenants.find_one({"_id": key["tenant_id"], "active": True})
    if not tenant:
        return None
    return Identity(tenant_id=tenant["_id"], name=tenant["name"], key_id=key_id)
