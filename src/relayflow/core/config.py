"""Application configuration for RelayFlow."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from relayflow.core.retries import RetryPolicy


class Settings(BaseSettings):
    """Validated application settings loaded from the environment."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="RELAYFLOW_",
        env_nested_delimiter="__",
        case_sensitive=False,
        extra="forbid",
    )

    app_name: str = "RelayFlow"

    environment: Literal[
        "development",
        "testing",
        "production",
    ] = "development"

    log_level: Literal[
        "DEBUG",
        "INFO",
        "WARNING",
        "ERROR",
        "CRITICAL",
    ] = "INFO"

    mongodb_uri: SecretStr = SecretStr(
        "mongodb://127.0.0.1:27018/?replicaSet=rs0&directConnection=true"
    )

    mongodb_database: str = Field(
        default="relayflow",
        min_length=1,
    )

    mongodb_max_pool_size: int = Field(
        default=20,
        ge=1,
        le=100,
    )

    mongodb_timeout_ms: int = Field(
        default=3000,
        ge=500,
        le=30000,
    )

    delivery_retry: RetryPolicy = RetryPolicy()
    delivery_concurrency: int = Field(default=4, ge=1, le=32)
    delivery_timeout_seconds: float = Field(default=5, ge=0.1, le=10)

    aws_region: str = "us-east-1"

    sqs_endpoint_url: str | None = None

    sqs_queue_url: str = ""

    outbox_poll_interval_seconds: float = Field(default=1.0, gt=0, le=60)

    outbox_lease_seconds: int = Field(default=30, ge=5, le=300)


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings."""
    return Settings()
