"""Validated public webhook endpoint contracts."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

EventName = Annotated[
    str, Field(max_length=80, pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
]


class EndpointConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: HttpUrl
    event_types: list[EventName] = Field(min_length=1, max_length=32)

    @field_validator("url")
    @classmethod
    def validate_url(cls, url: HttpUrl) -> HttpUrl:
        if url.scheme != "https" or url.port != 443:
            raise ValueError("Use HTTPS on port 443")
        if any(
            v is not None for v in (url.username, url.password, url.query, url.fragment)
        ):
            raise ValueError("Use a URL without credentials, query or fragment")
        return url

    @field_validator("event_types")
    @classmethod
    def unique_events(cls, names: list[str]) -> list[str]:
        if len(set(names)) != len(names):
            raise ValueError("Each event type may appear only once")
        return sorted(names)


class Endpoint(EndpointConfig):
    endpoint_id: str
    active: bool
    created_at: datetime


class EndpointCreated(Endpoint):
    """Registration response. The signing secret is returned only once."""

    signing_secret: str


class SigningSecret(BaseModel):
    endpoint_id: str
    signing_secret: str


class EndpointPage(BaseModel):
    items: list[Endpoint]
    next_cursor: str | None
