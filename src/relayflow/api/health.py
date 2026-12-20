"""Application liveness and readiness endpoints."""

from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel

from relayflow.db.mongodb import MongoDB

router = APIRouter(tags=["Health"])


class HealthResponse(BaseModel):
    """Application liveness information."""

    status: Literal["ok"]
    service: str
    version: str


class ReadinessResponse(BaseModel):
    """Application dependency readiness information."""

    status: Literal["ready", "degraded"]
    database: Literal["connected", "unavailable"]


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Check application liveness",
)
async def health_check(request: Request) -> HealthResponse:
    """Return the application liveness status."""
    return HealthResponse(
        status="ok",
        service=request.app.title,
        version=request.app.version,
    )


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={
        503: {
            "model": ReadinessResponse,
            "description": "Database unavailable",
        }
    },
    summary="Check application readiness",
)
async def readiness_check(
    request: Request,
    response: Response,
) -> ReadinessResponse:
    """Verify MongoDB connectivity."""
    mongodb: MongoDB = request.app.state.mongodb

    if not await mongodb.ping():
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

        return ReadinessResponse(
            status="degraded",
            database="unavailable",
        )

    return ReadinessResponse(
        status="ready",
        database="connected",
    )
