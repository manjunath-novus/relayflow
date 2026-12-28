"""Bounded HTTPS delivery with reclaimable leases."""

import asyncio
import logging
import ssl

import h11
from pydantic import ValidationError
from pymongo.errors import PyMongoError

from relayflow.core.config import get_settings
from relayflow.core.deliveries import Claim, Outcome
from relayflow.core.destinations import ResolutionUnavailable, UnsafeDestination
from relayflow.core.signatures import SigningKeys, SigningKeyUnavailable
from relayflow.core.telemetry import configure, emit
from relayflow.db.deliveries import DeliveryStore
from relayflow.db.mongodb import MongoDB
from relayflow.https import WebhookSender

log = logging.getLogger(__name__)


class DeliveryWorker:
    def __init__(self, store: DeliveryStore, sender: WebhookSender, timeout: float):
        self.store = store
        self.sender = sender
        self.timeout = timeout

    async def attempt(self, job: Claim) -> Outcome:
        try:
            target = await self.store.load(job)
        except ValidationError:
            return Outcome("skipped", reason="invalid_endpoint")
        except SigningKeyUnavailable:
            return Outcome("skipped", reason="invalid_signing_key")
        if target is None:
            return Outcome("skipped", reason="inactive_or_changed")
        config, body, signing_key = target
        try:
            async with asyncio.timeout(self.timeout):
                code = await self.sender.post(
                    config, body, job.delivery_id, signing_key
                )
        except UnsafeDestination:
            return Outcome("skipped", reason="unsafe_destination")
        except ResolutionUnavailable:
            return Outcome("failed", reason="dns")
        except TimeoutError:
            return Outcome("failed", reason="timeout")
        except ssl.SSLCertVerificationError:
            return Outcome("failed", reason="certificate")
        except (OSError, h11.ProtocolError):
            return Outcome("failed", reason="transport")
        if 200 <= code < 300:
            return Outcome("delivered", code)
        return Outcome("failed", code, "http")

    async def deliver_one(self) -> bool:
        job = await self.store.claim()
        if job is None:
            return False
        # Database failures and cancellation leave the lease for recovery.
        async with asyncio.timeout(20):
            outcome = await self.attempt(job)
            if not await self.store.finish(job, outcome):
                emit(
                    "delivery",
                    "stale_lease",
                    {"DeliveryStaleLeaseCount": (1, "Count")},
                    delivery_id=job.delivery_id,
                )
        return True

    async def run(self) -> None:
        while True:
            try:
                if not await self.deliver_one():
                    await asyncio.sleep(1)
            except (PyMongoError, TimeoutError) as exc:
                log.warning("Delivery storage error (%s)", type(exc).__name__)
                await asyncio.sleep(2)


async def main() -> None:
    settings = get_settings()
    configure(settings.environment)
    mongo = MongoDB(settings)
    try:
        store = DeliveryStore(
            mongo,
            settings.delivery_retry,
            SigningKeys(settings.webhook_master_key),
        )
        await store.ensure_indexes()
        worker = DeliveryWorker(
            store, WebhookSender(), settings.delivery_timeout_seconds
        )
        async with asyncio.TaskGroup() as group:
            for _ in range(settings.delivery_concurrency):
                group.create_task(worker.run())
    finally:
        await mongo.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
