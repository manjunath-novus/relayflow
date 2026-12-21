"""Exercise the public lifecycle contract without a database server."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import ConnectionFailure
from pymongo.results import UpdateResult

from relayflow.core.keys import IssuedKey, digest, identifier, issue_key
from relayflow.main import create_app


@pytest.fixture
def account() -> Iterator[tuple[TestClient, IssuedKey, AsyncMock]]:
    key = issue_key()
    with patch("relayflow.main.MongoDB") as factory:
        db = factory.return_value.database
        factory.return_value.close = AsyncMock()
        db.api_keys.find_one = AsyncMock(
            return_value={"tenant_id": "alpha", "digest": digest(key.token)}
        )
        db.tenants.find_one = AsyncMock(return_value={"_id": "alpha", "name": "Alpha"})
        update = db.api_keys.update_one = AsyncMock(
            return_value=UpdateResult({"n": 1}, acknowledged=True)
        )
        with TestClient(create_app()) as http:
            http.headers["Authorization"] = f"Bearer {key.token}"
            yield http, key, update


Account = tuple[TestClient, IssuedKey, AsyncMock]


def test_rotate(account: Account) -> None:
    http, key, update = account
    res = http.post(f"/v1/api-keys/{key.key_id}/rotate")
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    new = res.json()["api_key"]
    assert new != key.token and identifier(new) == key.key_id
    assert key.token not in res.text
    assert update.await_args is not None
    selector, change = update.await_args.args
    assert selector == {
        "_id": key.key_id,
        "tenant_id": "alpha",
        "active": True,
        "digest": digest(key.token),
    }
    assert change["$set"]["digest"] == digest(new)
    assert new not in str(change)


def test_revoke(account: Account) -> None:
    http, key, update = account
    res = http.delete(f"/v1/api-keys/{key.key_id}")
    assert res.status_code == 204 and not res.content
    assert update.await_args is not None
    selector, change = update.await_args.args
    assert selector["digest"] == digest(key.token)
    assert selector["tenant_id"] == "alpha"
    assert change["$set"]["active"] is False
    assert "digest" in change["$unset"]


@pytest.mark.parametrize(("method", "suffix"), [("POST", "/rotate"), ("DELETE", "")])
@pytest.mark.parametrize("case", ["foreign", "missing", "stale", "offline"])
def test_protect_credential(
    account: Account, method: str, suffix: str, case: str
) -> None:
    http, key, update = account
    target = key.key_id
    if case == "foreign":
        target = issue_key().key_id
    elif case == "missing":
        del http.headers["Authorization"]
    elif case == "stale":
        update.return_value = UpdateResult({"n": 0}, acknowledged=True)
    else:
        update.side_effect = ConnectionFailure("internal details")
    res = http.request(
        method, f"/v1/api-keys/{target}{suffix}", headers={"X-Tenant-ID": "beta"}
    )
    assert (
        res.status_code
        == {"foreign": 404, "missing": 401, "stale": 409, "offline": 503}[case]
    )
    if case in {"foreign", "missing"}:
        update.assert_not_awaited()
    assert "internal details" not in res.text and key.token not in res.text
