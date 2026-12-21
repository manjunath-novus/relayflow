"""Generate high-entropy bearer keys. Never log the token."""

import hashlib
import re
import secrets
from dataclasses import dataclass, field

_PATTERN = re.compile(r"(rf_[0-9a-f]{32})\.[A-Za-z0-9_-]{43}")


@dataclass(frozen=True)
class IssuedKey:
    key_id: str
    token: str = field(repr=False)


def issue_key() -> IssuedKey:
    key_id = "rf_" + secrets.token_hex(16)
    return IssuedKey(key_id, f"{key_id}.{secrets.token_urlsafe(32)}")


def identifier(token: str) -> str | None:
    match = _PATTERN.fullmatch(token)
    return match[1] if match else None


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()
