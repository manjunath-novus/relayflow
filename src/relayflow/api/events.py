"""Authenticated event ingestion and retrieval."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pymongo.errors import PyMongoError

from relayflow.api.tenants import current_principal
from relayflow.core.deliveries import AttemptHistory, DeliveryPage, ReplayReceipt
from relayflow.core.events import (
    MAX_BYTES,
    EventInput,
    EventSummary,
    Receipt,
    StoredEvent,
    decode_event,
)
from relayflow.db.credentials import Principal
from relayflow.db.deliveries import DeliveryNotReplayable, DeliveryStore
from relayflow.db.events import EventStore, FanoutLimit, IdempotencyConflict
from relayflow.db.rate_limits import TenantRateLimit

router = APIRouter(prefix="/v1/events", tags=["Events"])


async def scoped_events(
    request: Request, actor: Annotated[Principal, Depends(current_principal)]
) -> AsyncIterator[EventStore]:
    try:
        yield EventStore(request.app.state.mongodb, actor.identity.tenant_id)
    except PyMongoError:
        raise HTTPException(503, "Event storage unavailable") from None


Store = Annotated[EventStore, Depends(scoped_events)]


async def admit_write(request: Request, store: EventStore) -> None:
    limit = request.app.state.settings.event_writes_per_minute
    admission = await TenantRateLimit(store.mongo, limit).admit(store.tenant_id)
    if not admission.allowed:
        raise HTTPException(
            429,
            "Tenant write rate exceeded",
            headers={
                "Retry-After": str(admission.retry_after),
                "Cache-Control": "no-store",
            },
        )


async def read_event(request: Request) -> EventInput:
    media = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media != "application/json":
        raise HTTPException(415, "Expected application/json")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Event exceeds 64 KiB")
        raw.extend(chunk)
    try:
        return decode_event(bytes(raw))
    except (ValueError, RecursionError):
        raise HTTPException(422, "Invalid event type or JSON payload") from None


@router.post(
    "",
    status_code=202,
    responses={429: {"description": "Tenant write quota exceeded"}},
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": EventInput.model_json_schema()}},
        }
    },
)
async def publish_event(
    request: Request,
    response: Response,
    store: Store,
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9._:-]{1,128}$")
    ] = None,
) -> Receipt:
    """Accept an event and record its pending queue publication."""
    await admit_write(request, store)
    if len(request.headers.getlist("idempotency-key")) > 1:
        raise HTTPException(422, "Only one Idempotency-Key is allowed")
    event = await read_event(request)
    try:
        receipt = await store.publish(event, idempotency_key)
    except IdempotencyConflict:
        raise HTTPException(
            409, "Idempotency key reused with a different event"
        ) from None
    except FanoutLimit:
        raise HTTPException(422, "Too many matching subscriptions") from None
    response.headers["Location"] = f"/v1/events/{receipt.event_id}"
    return receipt


@router.get("")
async def recent_events(
    response: Response, store: Store, limit: Annotated[int, Query(ge=1, le=100)] = 50
) -> list[EventSummary]:
    """Latest accepted events with counts of scheduled jobs by current status."""
    response.headers["Cache-Control"] = "no-store"
    return await store.recent(limit)


@router.get("/{event_id}")
async def get_event(event_id: str, response: Response, store: Store) -> StoredEvent:
    event = await store.get(event_id)
    if event is None:
        raise HTTPException(404, "Event not found")
    response.headers["Cache-Control"] = "no-store"
    return event


@router.get("/{event_id}/deliveries")
async def deliveries(
    event_id: str,
    response: Response,
    store: Store,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    exhausted_only: bool = False,
    cursor: Annotated[str | None, Query(max_length=128)] = None,
) -> DeliveryPage:
    """List delivery outcomes for an event owned by the authenticated tenant."""
    page = await DeliveryStore(store.mongo).page(
        store.tenant_id, event_id, cursor, limit, exhausted_only=exhausted_only
    )
    if page is None:
        raise HTTPException(404, "Event not found")
    response.headers["Cache-Control"] = "no-store"
    return page


@router.get("/{event_id}/deliveries/{delivery_id}/attempts")
async def delivery_attempts(
    event_id: str, delivery_id: str, response: Response, store: Store
) -> AttemptHistory:
    """Return completed outcomes and the total claim count for one owned job."""
    history = await DeliveryStore(store.mongo).history(
        store.tenant_id, event_id, delivery_id
    )
    if history is None:
        raise HTTPException(404, "Delivery not found")
    response.headers["Cache-Control"] = "no-store"
    return history


@router.post(
    "/{event_id}/deliveries/{delivery_id}/replay",
    status_code=202,
    responses={429: {"description": "Tenant write quota exceeded"}},
)
async def replay_delivery(
    event_id: str, delivery_id: str, request: Request, response: Response, store: Store
) -> ReplayReceipt:
    """Queue a fresh attempt cycle for one failed delivery owned by this tenant."""
    await admit_write(request, store)
    try:
        replay_count = await DeliveryStore(store.mongo).replay(
            store.tenant_id, event_id, delivery_id
        )
    except DeliveryNotReplayable:
        raise HTTPException(409, "Only failed deliveries can be replayed") from None
    if replay_count is None:
        raise HTTPException(404, "Delivery not found")
    response.headers["Cache-Control"] = "no-store"
    return ReplayReceipt(delivery_id=delivery_id, replay_count=replay_count)
