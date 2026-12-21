"""Authenticated tenant identity."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pymongo.errors import PyMongoError

from relayflow.core.keys import digest
from relayflow.db.credentials import Principal
from relayflow.db.tenants import Identity, authenticate

router = APIRouter(prefix="/v1", tags=["Tenants"])
bearer = HTTPBearer(auto_error=False, scheme_name="RelayFlowKey")


async def current_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Principal:
    if credentials:
        try:
            identity = await authenticate(
                request.app.state.mongodb, credentials.credentials
            )
        except PyMongoError:
            raise HTTPException(503, "Authentication unavailable") from None
        if identity:
            return Principal(identity, digest(credentials.credentials))
    raise HTTPException(401, "Invalid API key", headers={"WWW-Authenticate": "Bearer"})


@router.get("/tenants/me")
async def tenant_profile(
    response: Response, actor: Annotated[Principal, Depends(current_principal)]
) -> Identity:
    response.headers["Cache-Control"] = "no-store"
    return actor.identity
