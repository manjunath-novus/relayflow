"""The console must be public without embedding any tenant data."""

from fastapi.testclient import TestClient

from relayflow.main import create_app


def test_console_assets() -> None:
    with TestClient(create_app()) as http:
        home = http.get("/console")
        assert home.status_code == 200
        assert "frame-ancestors 'none'" in home.headers["content-security-policy"]
        assert "connect-src 'self'" in home.headers["content-security-policy"]
        for name in ("app.js", "console.css", "demo.js"):
            path = f"/console/{name}"
            assert path in home.text
            asset = http.get(path)
            assert asset.status_code == 200
            assert asset.headers["cache-control"] == "no-store"
        assert http.get("/console/main.py").status_code in {404, 422}
        assert "/console" not in http.get("/openapi.json").json()["paths"]
