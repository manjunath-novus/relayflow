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
Production needs network-level egress controls and webhook signatures.

## State and recovery

A claim atomically changes a due job to sending and replaces its lease token.
A 30-second lease covers the 20-second work budget after claim. An expired
job can be reclaimed. The previous token cannot overwrite the new result.
Attempts count claims, including interrupted and skipped work. History stores
completed outcomes only. An accepted POST followed by a crash before the
result write can produce another POST. Receivers should persist the delivery
ID atomically with their business change. Failed jobs are terminal in this
version. Scheduled HTTP retries, dead-letter handling and replay remain future work.

## Tracking

GET /v1/events/{event_id}/deliveries requires the event owner's bearer token.
The response contains items and next_cursor. Pass limit (1 to 100, default 20)
and cursor to continue in delivery ID order. A foreign or missing event returns
404. An empty page can mean the consumer has not run or there were no matches.
Compare with matched_count on the event receipt. Pages can change as jobs arrive.

Each item exposes delivery_id, endpoint_id, status, attempts, http_status,
reason and finished_at. No payload, endpoint URL or lease token is exposed.
The tenant_event_deliveries index supports paging. The partial deliveries_due
index omits completed jobs by indexing only records with available_at.
