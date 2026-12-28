"""Per-endpoint signing keys and the RelayFlow webhook signature protocol."""

import base64
import hashlib
import hmac
import secrets
import time

from pydantic import SecretStr


class SigningKeyUnavailable(Exception):
    """The application master key is missing or invalid."""


class SigningKeys:
    """Derive endpoint signing keys without storing plaintext in MongoDB."""

    def __init__(self, master: SecretStr | None) -> None:
        if master is None or len(master.get_secret_value().encode()) < 32:
            raise SigningKeyUnavailable
        self._master = master.get_secret_value().encode()

    def create(self, endpoint_id: str) -> tuple[str, bytes, str]:
        salt = secrets.token_bytes(32)
        key = self.derive(endpoint_id, salt.hex())
        encoded = base64.urlsafe_b64encode(key).rstrip(b"=").decode()
        return salt.hex(), key, "whsec_" + encoded

    def derive(self, endpoint_id: str, salt_hex: str) -> bytes:
        try:
            salt = bytes.fromhex(salt_hex)
        except (TypeError, ValueError):
            raise SigningKeyUnavailable from None
        if len(salt) != 32:
            raise SigningKeyUnavailable
        message = b"relayflow/webhook/v1\0" + endpoint_id.encode() + b"\0" + salt
        return hmac.digest(self._master, message, hashlib.sha256)


def signature(timestamp: str, body: bytes, key: bytes) -> str:
    digest = hmac.digest(key, timestamp.encode("ascii") + b"." + body, hashlib.sha256)
    return "v1=" + digest.hex()


def verify_signature(
    timestamp: str,
    body: bytes,
    key: bytes,
    supplied: str,
    *,
    now: int | None = None,
    tolerance_seconds: int = 300,
) -> bool:
    """Verify the raw body and reject stale or future timestamps."""
    if (
        not timestamp.isascii()
        or not timestamp.isdecimal()
        or len(timestamp) > 12
        or not supplied.isascii()
        or tolerance_seconds < 0
    ):
        return False
    sent_at = int(timestamp)
    current = int(time.time()) if now is None else now
    if abs(current - sent_at) > tolerance_seconds:
        return False
    return hmac.compare_digest(signature(timestamp, body, key), supplied)
