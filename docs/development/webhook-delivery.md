# HTTPS delivery and status

## Local verification

Start the default Compose services and run the index command in
[sqs-consumer.md](sqs-consumer.md). Leave the delivery profile off for tests.

```powershell
$env:RELAYFLOW_TEST_MONGO = "1"
$env:RELAYFLOW_TEST_SQS = "1"
try {
    uv run pytest -q -W error -rs
}
finally {
    Remove-Item Env:RELAYFLOW_TEST_MONGO, Env:RELAYFLOW_TEST_SQS
}
```

The end-to-end test uses a temporary database, a temporary ElasticMQ queue
and a loopback TLS server. It generates a one-day test certificate using
OpenSSL (also bundled with Git for Windows). Only the test substitutes DNS
and the socket destination. The sender still checks the hostname and certificate.
If the test skips, inspect the skip reason and check that OpenSSL is available.

## Operating the worker

Default Compose starts the publisher and consumer. It leaves deliveries pending.
The following optional command can send real requests for **all pending work**.
Use only with test data and approved receivers. Review the backlog first.

```powershell
docker compose --profile delivery up -d --build delivery
docker compose logs --tail 30 delivery
docker compose --profile delivery stop delivery
```

The worker runs four tasks by default (RELAYFLOW_DELIVERY_CONCURRENCY, 1 to 32).
Each attempt has a five-second timeout including DNS and TLS
(RELAYFLOW_DELIVERY_TIMEOUT_SECONDS, 0.1 to 10). Set these values in the delivery
service environment when using Compose. The worker uses no AWS credentials.

## Receiver contract

The worker POSTs UTF-8 JSON with event_id, type and data. Use the stable
X-RelayFlow-Delivery header for deduplication per event and endpoint. A 2xx
response completes the job. Other final status codes, DNS resolution failures,
timeouts and transport errors are recorded as failures. Unsafe destinations,
inactive endpoints and mismatched subscription snapshots are skipped. The
worker reads only enough HTTP/1.1 data to parse the final status, with a 16 KiB
header budget. It does not follow redirects or persist receiver bodies.

The API records endpoint revisions on new events. Each PUT changes the revision,
including an identical PUT. Events from before revision tracking are skipped
because their original destination cannot be verified. Publish a new test event
after upgrading. A change after the final database check cannot recall an
in-flight request. DNS is checked again for every send. The worker connects
to one validated address and uses the registered hostname for TLS and Host.
Production needs network-level egress controls. Every request is authenticated
with the endpoint signing protocol documented in
[webhook-signatures.md](webhook-signatures.md).

## State and recovery

A claim atomically changes a due job to sending and replaces its lease token.
A 30-second lease covers the 20-second work budget after claim. An expired
job can be reclaimed. The previous token cannot overwrite the new result.
Attempts count claims, including interrupted and skipped work. History stores
completed outcomes only. An accepted POST followed by a crash before the
result write can produce another POST. Receivers should persist the delivery
ID atomically with their business change. The worker schedules transient
failures in MongoDB. The retry budget applies to claims, so an interrupted
last claim can exhaust the budget without a confirmed receiver response.
A terminal failure stays closed until an explicit replay. See
[manual-replay.md](manual-replay.md) for the tenant-scoped API and receiver
deduplication considerations.

## Retry policy

Retry temporary DNS and transport failures, timeouts and HTTP 408, 429, 500,
502, 503 and 504. Stop on other responses, certificate verification failure
or any skipped destination. Retry-After is not yet interpreted. A receiver
may have processed a POST before a timeout, so every retry keeps the same ID.

Set these environment variables consistently on all delivery workers.
Compose reads overrides from the shell or .env when creating the container.

| Setting | Default | Range |
| --- | --- | --- |
| RELAYFLOW_DELIVERY_RETRY__MAX_ATTEMPTS | 5 | 1 to 10, including initial claim |
| RELAYFLOW_DELIVERY_RETRY__BASE_SECONDS | 5 | 1 to 3600 |
| RELAYFLOW_DELIVERY_RETRY__CAP_SECONDS | 60 | Base to 3600 |

After failure number n, draw a delay uniformly between zero and
`min(cap, base * 2 ** (n - 1))` seconds. With defaults the four retry windows
end at 5, 10, 20 and 40 seconds. These are scheduling bounds. Polling and
backlog can delay actual execution. The worker releases the lease and records
the attempt and due time in one conditional write. No worker sleeps per job.

The deliveries_due index orders claims. A second partial index,
delivery_attempt_budget, supports closing due jobs at the claim limit. Both
exclude terminal records and add write overhead. When a final lease expires,
the next poll closes one over-budget record with reason attempt_limit.
Lowering the budget also affects existing work. Previously failed jobs stay
closed. Upgrade all delivery processes together, as old workers ignore retries.

Run the opt-in suite above. The local TLS test checks a 503 followed by a
204 and compares both requests. MongoDB checks advance due times explicitly
to exercise races without waiting for the wall clock.

## Tracking

GET /v1/events/{event_id}/deliveries requires the event owner's bearer token.
The response contains items and next_cursor. Pass limit (1 to 100, default 20)
and cursor to continue in delivery ID order. A foreign or missing event returns
404. An empty page can mean the consumer has not run or there were no matches.
Compare with matched_count on the event receipt. Pages can change as jobs arrive.

Each item exposes delivery_id, endpoint_id, status, attempts, http_status,
replay_count, reason, finished_at, next_retry_at and exhausted. A retrying job shows the
last result and its next due time. Exhausted identifies a failed job that
used its retry budget. No payload, endpoint URL or lease token is exposed.
Use exhausted_only=true to filter exhausted jobs. See [attempt history](dead-letters.md)
for individual outcomes and the separate queue failure path.
The tenant_event_deliveries index supports paging. The partial deliveries_due
index omits completed jobs by indexing only records with available_at.
