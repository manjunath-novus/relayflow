"""Measure authenticated FastAPI ingestion against a disposable local replica set."""

import argparse
import asyncio
import json
import math
import platform
from dataclasses import asdict, dataclass
from importlib.metadata import version
from pathlib import Path
from statistics import median
from time import perf_counter
from uuid import uuid4

from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr

from relayflow.core.config import Settings
from relayflow.core.events import Receipt
from relayflow.db.deliveries import DeliveryStore
from relayflow.db.mongodb import MongoDB
from relayflow.db.tenants import provision
from relayflow.indexes import ensure_indexes
from relayflow.main import create_app

ENDPOINTS = ("ep_a", "ep_b")
WARMUP = 8
URI = "mongodb://127.0.0.1:27018/?replicaSet=rs0&directConnection=true"


@dataclass(frozen=True)
class Profile:
    requests: int = 100
    concurrency: int = 8
    runs: int = 3

    def __post_init__(self) -> None:
        if not 2 <= self.requests <= 1000:
            raise ValueError("requests must be between 2 and 1000")
        if not 1 <= self.concurrency <= min(32, self.requests):
            raise ValueError("concurrency must be 1..32 and no larger than requests")
        if not 1 <= self.runs <= 10:
            raise ValueError("runs must be between 1 and 10")

    @property
    def quota(self) -> int:
        return max(120, self.requests + WARMUP + 1)


@dataclass(frozen=True)
class Result:
    seconds: float
    requests_per_second: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    accepted: int
    events: int
    outbox: int
    jobs: int


def percentile(samples: list[float], percent: int) -> float:
    """Nearest rank, with no interpolation."""
    if not samples or not 1 <= percent <= 100:
        raise ValueError("expected samples and a percentile in 1..100")
    return sorted(samples)[math.ceil(len(samples) * percent / 100) - 1]


async def submit(client: AsyncClient, key: str) -> str:
    response = await client.post(
        "/v1/events",
        json={"type": "order.paid", "data": {"order": key}},
        headers={"Idempotency-Key": key},
    )
    if response.status_code != 202:
        raise RuntimeError(f"ingestion returned HTTP {response.status_code}")
    receipt = Receipt.model_validate(response.json())
    if receipt.matched_count != len(ENDPOINTS):
        raise RuntimeError("incorrect subscription snapshot")
    return receipt.event_id


async def verify(
    mongo: MongoDB, tenant: str, ids: set[str], expected: int
) -> tuple[int, int, int]:
    """Check persisted identities, then simulate two passes over each reference."""
    if len(ids) != expected:
        raise RuntimeError("unexpected number of distinct receipts")
    scope = {"tenant_id": tenant}
    db = mongo.database
    events = {row["_id"] async for row in db.events.find(scope, {"_id": 1})}
    outbox = {
        (row["_id"], row["event_id"], row["status"])
        async for row in db.outbox.find(scope)
    }
    if events != ids or outbox != {(key, key, "pending") for key in ids}:
        raise RuntimeError("receipt, event and outbox identities differ")
    store = DeliveryStore(mongo)
    for event_id in sorted(ids):
        for _ in range(2):
            if not await store.schedule(event_id):
                raise RuntimeError("missing event during scheduling")
    jobs = [
        (row["event_id"], row["endpoint_id"]) async for row in db.deliveries.find(scope)
    ]
    pairs = {(event, endpoint + tenant) for event in ids for endpoint in ENDPOINTS}
    if len(jobs) != len(pairs) or set(jobs) != pairs:
        raise RuntimeError("missing or duplicate delivery jobs")
    return len(events), len(outbox), len(jobs)


async def trial(mongo: MongoDB, profile: Profile, *, shared: bool) -> Result:
    identity, key = await provision(mongo, "Benchmark")
    tenant = identity.tenant_id
    await mongo.database.endpoints.insert_many(
        [
            {
                "_id": endpoint + tenant,
                "tenant_id": tenant,
                "active": True,
                "event_types": ["order.paid"],
            }
            for endpoint in ENDPOINTS
        ]
    )
    app = create_app()
    # ASGITransport does not run lifespan. Bind only the isolated local database.
    app.state.mongodb = mongo
    app.state.settings = Settings(
        environment="testing",
        mongodb_uri=SecretStr(URI),
        mongodb_database=mongo.database.name,
        event_writes_per_minute=profile.quota,
    )
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://localhost",
        headers={"Authorization": "Bearer " + key.token},
    ) as client:
        warm = {await submit(client, f"warm-{i}") for i in range(WARMUP)}
        if len(warm) != WARMUP:
            raise RuntimeError("warm-up receipts collided")
        pending = iter(range(profile.requests))
        samples: list[float] = []
        ids: set[str] = set()

        async def worker() -> None:
            for i in pending:
                request_key = "event-0" if shared else f"event-{i}"
                start = perf_counter()
                event_id = await submit(client, request_key)
                samples.append((perf_counter() - start) * 1000)
                ids.add(event_id)

        started = perf_counter()
        async with asyncio.TaskGroup() as group:
            for _ in range(profile.concurrency):
                group.create_task(worker())
        seconds = perf_counter() - started

        conflict = await client.post(
            "/v1/events",
            json={"type": "order.paid", "data": {"order": "changed"}},
            headers={"Idempotency-Key": "event-0"},
        )
        if conflict.status_code != 409:
            raise RuntimeError("changed payload was not rejected")
    if len(samples) != profile.requests or warm & ids:
        raise RuntimeError("invalid sample count or warm-up overlap")
    expected = 1 if shared else profile.requests
    events, outbox, jobs = await verify(mongo, tenant, ids | warm, expected + WARMUP)
    return Result(
        round(seconds, 6),
        round(len(samples) / seconds, 2),
        round(percentile(samples, 50), 2),
        round(percentile(samples, 95), 2),
        round(percentile(samples, 99), 2),
        len(samples),
        events - WARMUP,
        outbox - WARMUP,
        jobs - WARMUP * len(ENDPOINTS),
    )


async def benchmark(profile: Profile) -> dict[str, object]:
    name = "rf_bench_" + uuid4().hex
    settings = Settings(
        environment="testing",
        mongodb_uri=SecretStr(URI),
        mongodb_database=name,
        mongodb_max_pool_size=20,
        mongodb_timeout_ms=3000,
        event_writes_per_minute=profile.quota,
    )
    mongo = MongoDB(settings)
    try:
        info = await mongo.client.server_info()
        await ensure_indexes(mongo)
        await mongo.ensure_event_index()
        await mongo.ensure_rate_limit_index()
        await DeliveryStore(mongo).ensure_indexes()
        results: dict[str, list[Result]] = {"unique": [], "shared": []}
        for _ in range(profile.runs):
            for case in results:
                results[case].append(
                    await trial(mongo, profile, shared=case == "shared")
                )
        return {
            "scope": "in-process ASGI ingestion with local MongoDB",
            "profile": asdict(profile),
            "warmup_per_trial": WARMUP,
            "writes_per_minute": profile.quota,
            "environment": {
                "python": platform.python_version(),
                "system": platform.system(),
                "machine": platform.machine(),
                "mongodb": info["version"],
                **{lib: version(lib) for lib in ("fastapi", "httpx2", "pymongo")},
            },
            "trials": {
                case: [asdict(row) for row in rows] for case, rows in results.items()
            },
            "medians": {
                case: {
                    "requests_per_second": round(
                        median(r.requests_per_second for r in rows), 2
                    ),
                    "p95_ms": round(median(r.p95_ms for r in rows), 2),
                    "p99_ms": round(median(r.p99_ms for r in rows), 2),
                }
                for case, rows in results.items()
            },
        }
    finally:
        try:
            await mongo.client.drop_database(name)
        finally:
            await mongo.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    try:
        profile = Profile(args.requests, args.concurrency, args.runs)
    except ValueError as exc:
        parser.error(str(exc))
    report = asyncio.run(benchmark(profile))
    output = Path("benchmarks/output") / f"ingestion-{uuid4().hex}.json"
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["medians"], indent=2))
    print(f"Verified all trials. Report saved to {output}")


if __name__ == "__main__":
    main()
