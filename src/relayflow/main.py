"""FastAPI application factory for RelayFlow."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import FastAPI

from relayflow.api.console import router as console_router
from relayflow.api.credentials import router as credentials_router
from relayflow.api.endpoints import router as endpoints_router
from relayflow.api.events import router as events_router
from relayflow.api.health import router as health_router
from relayflow.api.tenants import router as tenant_router
from relayflow.core.config import get_settings
from relayflow.db.mongodb import MongoDB


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup and shutdown resources."""
    settings = get_settings()

    mongodb = MongoDB(settings)
    app.state.mongodb = mongodb

    try:
        yield
    finally:
        await mongodb.close()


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
        lifespan=lifespan,
    )
    app.state.settings = settings

    app.include_router(health_router)
    app.include_router(console_router)
    app.include_router(tenant_router)
    app.include_router(credentials_router)
    app.include_router(endpoints_router)
    app.include_router(events_router)

    return app


app = create_app()
