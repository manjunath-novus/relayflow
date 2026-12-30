# Event ingestion benchmark

How much work does RelayFlow save when clients retry the same event?
This experiment calls the real FastAPI route through HTTPX2's in-process
ASGI transport. MongoDB runs on loopback as a single-node replica set.

## Run from the repository root

Use Python 3.12, uv and Docker Compose. A running local replica set named
`rs0` on port 27018 can replace the two Compose commands.

```powershell
uv sync --locked
docker compose up -d --no-recreate --wait mongodb
docker compose run --rm --no-deps mongodb-init
uv run python -m benchmarks.ingestion --requests 100 --concurrency 8 --runs 3
```

The runner connects only to `127.0.0.1:27018`. It creates a random
`rf_bench_*` database and drops that database in a finally block. It never
uses the configured application database, registers a real URL or starts a
worker. A forced process termination can leave this temporary database behind.
The JSON report under `benchmarks/output/` contains measurements and versions.
Generated reports are ignored by Git.

## Workloads

Each run executes both cases in order. Each case gets a fresh tenant with
two synthetic subscription records and eight untimed, unique warm-up writes.
The only measured operation is authenticated `POST /v1/events` with a small
`order.paid` JSON body. Each worker submits its next request when the prior
one returns. The client and API share an event loop.

| Per trial at defaults | Unique keys | One shared key |
| --- | ---: | ---: |
| Measured 202 responses | 100 | 100 |
| Distinct event IDs | 100 | 1 |
| Pending outbox records | 100 | 1 |
| Jobs after scheduling twice | 200 | 2 |

The rate limiter remains active. To keep throttling separate from ingestion
performance, the benchmark uses the larger of 120 and the request count plus
nine writes per minute. The default trial fits the normal 120-write quota.
Limits are 2–1,000 requests, 1–32 workers up to the request count and 1–10 runs.

## What counts as a pass

Every response must be HTTP 202 with a valid receipt matching two endpoints.
After timing, the runner reuses a key with a changed payload and requires 409.
It compares exact receipt, event and pending outbox identities. It calls the
real database scheduler twice per event and verifies one job per endpoint.
The reported counts exclude warm-up work. Any failed check or unexpected HTTP
status aborts the series without publishing a success report.

The [integration tests](../tests/integration/test_benchmark_reliability.py)
also repeat scheduling concurrently while one job has completed and another
is leased. Both documents must remain unchanged and the original lease
holder must still be able to finish. CI checks these invariants without a
machine-dependent performance threshold.

## Interpreting the report

Throughput is completed requests divided by elapsed wall time for each batch.
Latency starts before the client call and ends after receipt validation.
The timer includes authentication, quota admission, database access and JSON
handling. Each percentile uses nearest rank. The summary takes the median
of each metric across runs. A median of per-run p95 values differs from a
percentile pooled across all requests.

The shared-key case measures repeated acknowledgements. Only the first
successful insert creates an event. The measurements exclude the HTTP network
hop, SQS, scheduling, external HTTPS delivery and receiver time. Small samples
make p99 sensitive to individual requests. Compare repeated runs on the same
machine with the same versions, workload and background load.

See the [recorded baseline](baseline.json) for every trial and the exact
software versions. The baseline used local MongoDB 7.0.26. Compose uses MongoDB
8.0, so expect different timings.
