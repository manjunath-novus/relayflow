"""Application health check endpoints."""

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

router = APIRouter(tags=["Health"])


class HealthResponse(BaseModel):
    """Response schema for the application health check."""

    status: Literal["ok"]
    service: str
    version: str


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Check application health",
)
async def health_check(request: Request) -> HealthResponse:
    """Return the application liveness status."""
    return HealthResponse(
        status="ok",
        service=request.app.title,
        version=request.app.version,
    )
