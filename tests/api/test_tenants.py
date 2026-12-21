"""Authentication at the HTTP boundary."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import ConnectionFailure

from relayflow.core.keys import digest, issue_key
from relayflow.main import create_app


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as http:
        yield http


@pytest.mark.parametrize("header", ["", "Basic abc", "Bearer bad", "Bearer rf_123.x"])
def test_reject_bad_headers(client: TestClient, header: str) -> None:
    res = client.get("/v1/tenants/me", headers={"Authorization": header})
    assert res.status_code == 401
    assert res.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("case", ["ok", "unknown", "wrong", "disabled", "offline"])
def test_identity(case: str) -> None:
    key = issue_key()
    record = {"tenant_id": "a", "digest": digest(key.token)}
    if case == "wrong":
        record["digest"] = digest(issue_key().token)
    with patch("relayflow.main.MongoDB") as factory:
        mongo = factory.return_value
        mongo.close = AsyncMock()
        keys = mongo.database.api_keys.find_one = AsyncMock(
            return_value=None if case == "unknown" else record
        )
        if case == "offline":
            keys.side_effect = ConnectionFailure("private driver detail")
        tenants = mongo.database.tenants.find_one = AsyncMock(
            return_value=None if case == "disabled" else {"_id": "a", "name": "Alpha"}
        )
        with TestClient(create_app()) as http:
            res = http.get(
                "/v1/tenants/me?tenant_id=b",
                headers={"Authorization": f"Bearer {key.token}", "X-Tenant-ID": "b"},
            )
    keys.assert_awaited_once_with({"_id": key.key_id, "active": True})
    assert key.token not in res.text and "digest" not in res.text
    assert "private driver detail" not in res.text
    if case == "ok":
        tenants.assert_awaited_once_with({"_id": "a", "active": True})
        assert res.status_code == 200
        assert res.json() == {"tenant_id": "a", "name": "Alpha", "key_id": key.key_id}
        assert res.headers["cache-control"] == "no-store"
    else:
        assert res.status_code == (503 if case == "offline" else 401)
