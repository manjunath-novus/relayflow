"""Each bearer may manage only the credential presented with the request."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from pymongo.errors import PyMongoError

from relayflow.api.tenants import current_principal
from relayflow.db.credentials import Principal, revoke, rotate

router = APIRouter(prefix="/v1/api-keys", tags=["API keys"])


class Rotation(BaseModel):
    key_id: str
    api_key: str = Field(repr=False)


def own_key(
    key_id: str, actor: Annotated[Principal, Depends(current_principal)]
) -> Principal:
    if key_id != actor.identity.key_id:
        raise HTTPException(404, "API key not found")
    return actor


Actor = Annotated[Principal, Depends(own_key)]


@router.post("/{key_id}/rotate")
async def rotate_key(request: Request, response: Response, actor: Actor) -> Rotation:
    """Replace the current secret immediately. Save the new token once."""
    try:
        key = await rotate(request.app.state.mongodb, actor)
    except PyMongoError:
        raise HTTPException(503, "Rotation outcome unknown") from None
    if key is None:
        raise HTTPException(409, "Credential changed")
    response.headers["Cache-Control"] = "no-store"
    return Rotation(key_id=key.key_id, api_key=key.token)


@router.delete("/{key_id}", status_code=204)
async def revoke_key(request: Request, actor: Actor) -> Response:
    """Permanently disable this key, even if it is the last one."""
    try:
        changed = await revoke(request.app.state.mongodb, actor)
    except PyMongoError:
        raise HTTPException(503, "Revocation outcome unknown") from None
    if not changed:
        raise HTTPException(409, "Credential changed")
    return Response(status_code=204)
