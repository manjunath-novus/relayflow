"""Manage destinations. Registration never contacts the supplied URL."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pymongo.errors import PyMongoError

from relayflow.api.tenants import current_principal
from relayflow.core.config import Settings
from relayflow.core.destinations import (
    ResolutionUnavailable,
    UnsafeDestination,
    check_destination,
)
from relayflow.core.endpoints import (
    Endpoint,
    EndpointConfig,
    EndpointCreated,
    EndpointPage,
    EventName,
    SigningSecret,
)
from relayflow.core.signatures import SigningKeys, SigningKeyUnavailable
from relayflow.db.credentials import Principal
from relayflow.db.endpoints import EndpointStore

router = APIRouter(prefix="/v1/endpoints", tags=["Webhook endpoints"])


async def scoped_store(
    request: Request, actor: Annotated[Principal, Depends(current_principal)]
) -> AsyncIterator[EndpointStore]:
    try:
        settings: Settings = request.app.state.settings
        keys = (
            SigningKeys(settings.webhook_master_key)
            if settings.webhook_master_key is not None
            else None
        )
        yield EndpointStore(request.app.state.mongodb, actor.identity.tenant_id, keys)
    except PyMongoError:
        raise HTTPException(503, "Endpoint storage unavailable") from None


Store = Annotated[EndpointStore, Depends(scoped_store)]


async def validated(config: EndpointConfig) -> EndpointConfig:
    try:
        await check_destination(config.url)
    except UnsafeDestination:
        raise HTTPException(422, "Use a public HTTPS hostname") from None
    except ResolutionUnavailable:
        raise HTTPException(503, "Destination resolution unavailable") from None
    return config


CheckedConfig = Annotated[EndpointConfig, Depends(validated)]


@router.get("")
async def list_endpoints(
    store: Store,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str, Query(pattern=r"^ep_[0-9a-f]{32}$")] | None = None,
    event_type: EventName | None = None,
    active: bool = True,
) -> EndpointPage:
    """Return endpoints in ascending ID order within the authenticated tenant."""
    return await store.page(limit, cursor, event_type, active)


@router.post("", status_code=201)
async def register_endpoint(
    store: Store, config: CheckedConfig, response: Response
) -> EndpointCreated:
    try:
        created = await store.create(config)
    except SigningKeyUnavailable:
        raise HTTPException(503, "Webhook signing is not configured") from None
    response.headers["Cache-Control"] = "no-store"
    return created


@router.post("/{endpoint_id}/rotate-secret")
async def rotate_secret(
    endpoint_id: str, store: Store, response: Response
) -> SigningSecret:
    try:
        secret = await store.rotate_secret(endpoint_id)
    except SigningKeyUnavailable:
        raise HTTPException(503, "Webhook signing is not configured") from None
    if secret is None:
        raise HTTPException(404, "Active endpoint not found")
    response.headers["Cache-Control"] = "no-store"
    return secret


@router.get("/{endpoint_id}")
async def get_endpoint(endpoint_id: str, store: Store) -> Endpoint:
    endpoint = await store.get(endpoint_id)
    if endpoint is None:
        raise HTTPException(404, "Endpoint not found")
    return endpoint


@router.put("/{endpoint_id}")
async def replace_endpoint(
    endpoint_id: str, store: Store, config: CheckedConfig
) -> Endpoint:
    """Replace the full configuration of an active endpoint."""
    endpoint = await store.replace(endpoint_id, config)
    if endpoint is None:
        raise HTTPException(404, "Active endpoint not found")
    return endpoint


@router.delete("/{endpoint_id}", status_code=204)
async def deactivate_endpoint(endpoint_id: str, store: Store) -> Response:
    """Disable delivery while preserving the record for history."""
    if not await store.deactivate(endpoint_id):
        raise HTTPException(404, "Endpoint not found")
    return Response(status_code=204)
