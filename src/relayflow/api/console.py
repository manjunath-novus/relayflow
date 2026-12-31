"""Serve the console from the API origin without exposing a directory."""

from pathlib import Path
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter(include_in_schema=False)
FILES = Path(__file__).resolve().parents[1] / "console"
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
        "form-action 'none'; base-uri 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


@router.get("/console")
async def console() -> FileResponse:
    return FileResponse(FILES / "index.html", headers=HEADERS)


@router.get("/console/{asset}")
async def assets(asset: Literal["app.js", "console.css", "demo.js"]) -> FileResponse:
    kind = "text/css" if asset.endswith(".css") else "text/javascript"
    return FileResponse(FILES / asset, media_type=kind, headers=HEADERS)
