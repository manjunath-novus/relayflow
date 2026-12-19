"""FastAPI application factory for RelayFlow."""

from importlib.metadata import version

from fastapi import FastAPI

from relayflow.api.health import router as health_router
from relayflow.core.config import get_settings


def create_app() -> FastAPI:
    """Create and configure the RelayFlow API application."""
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version=version("relayflow"),
        description=(
            "A distributed webhook delivery platform for reliable "
            "event ingestion, asynchronous delivery, and failure recovery."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    app.include_router(health_router)

    return app


app = create_app()
