"""Atomic, self-service API key changes."""

import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime

from relayflow.core.keys import IssuedKey, digest
from relayflow.db.mongodb import MongoDB
from relayflow.db.tenants import Identity


@dataclass(frozen=True)
class Principal:
    identity: Identity
    fingerprint: str = field(repr=False)

    def active_key(self) -> dict[str, str | bool]:
        """Bind the write to the exact credential that authenticated."""
        return {
            "_id": self.identity.key_id,
            "tenant_id": self.identity.tenant_id,
            "digest": self.fingerprint,
            "active": True,
        }


async def rotate(mongo: MongoDB, actor: Principal) -> IssuedKey | None:
    key_id = actor.identity.key_id
    replacement = IssuedKey(key_id, f"{key_id}.{secrets.token_urlsafe(32)}")
    result = await mongo.database.api_keys.update_one(
        actor.active_key(),
        {
            "$set": {
                "digest": digest(replacement.token),
                "rotated_at": datetime.now(UTC),
            }
        },
    )
    return replacement if result.matched_count == 1 else None


async def revoke(mongo: MongoDB, actor: Principal) -> bool:
    result = await mongo.database.api_keys.update_one(
        actor.active_key(),
        {
            "$set": {"active": False, "revoked_at": datetime.now(UTC)},
            "$unset": {"digest": ""},
        },
    )
    return bool(result.matched_count)
