# Event ingestion

Send a bearer token and an application/json body to POST /v1/events.

```json
{"type":"order.paid","data":{"order_id":"ORD-1024","amount":2499}}
```

The server returns 202 after MongoDB acknowledges the event insert. The
receipt contains event_id, status (accepted) and matched_count. Follow the
Location header with the same tenant's credentials to read the event.
Other tenants receive 404. The response excludes internal routing details.

The stored endpoint IDs reflect active subscriptions read when accepting the
event. Zero matches are allowed. Subscription lookup and insert are separate
operations, so a simultaneous change may affect which IDs are captured.
This phase does not enqueue jobs, contact destinations or guarantee delivery.

## Limits and errors

- 413 for a body larger than 65,536 bytes including the envelope.
- 415 for a media type other than application/json.
- 422 for invalid UTF-8 JSON, duplicate keys, invalid event names or extra
  envelope fields. Data must be an object. Keys cannot contain dots or NUL
  or start with a dollar sign. Use finite numbers and signed 64-bit integers.
  The maximum JSON path depth is 32 from the root.
- 422 if more than 1,000 subscriptions match. No partial list is saved.
- 503 on a database error. A timeout may occur after a write succeeds.

## Retrying safely

Supply one Idempotency-Key header for each logical publish. Use 1 to 128
ASCII letters, digits, periods, colons, underscores or hyphens. Omit it only
when each call should create a new event. Keep keys free of secrets.

- Same tenant, key and event return the original 202 receipt with the same
  event ID, Location and subscription count, even if subscriptions change.
- A different event with the same tenant and key returns 409.
- Different tenants can reuse a key. Key retention follows event retention.
- After a timeout, retry the same request with the original key.

The fingerprint covers type and data. Object field order and JSON whitespace
are ignored. Array order matters. Numeric values follow Python JSON parsing
and serialization, so 1 and 1.0 are distinct. No Unicode normalization is applied.

Run the index setup command after rebuilding the API.

    docker compose exec -T api python -m relayflow.indexes

The tenant_event_idempotency unique partial index covers tenant_id and
idempotency_key only for string keys. The application ensures the index on
the first keyed write per process. The database account needs index creation
permission. Do not remove this index while the service is running.

A lookup is only a fast path. If simultaneous requests both miss, the unique
index admits one insert. A duplicate writer reads the winner and checks its
fingerprint before returning the receipt. This protects ingestion only.
It cannot guarantee exactly-once effects at the receiving HTTP endpoint.

## Durable queue handoff

Each accepted event and its pending outbox record are inserted in one MongoDB
transaction. The outbox record uses the event ID as its own ID and stores the
tenant, creation time, availability time, status and attempt count. A unique
document ID prevents duplicate outbox rows for one event.

This closes the database-to-queue dual-write gap. If the transaction fails,
neither document is committed. A separate publisher can later find pending
records using the `outbox_pending_schedule` index and send them to SQS. Queue
publishing is not active yet, so accepted events remain stored and pending.
MongoDB transactions require the local replica set or a transaction-capable
MongoDB deployment.

The publisher leases due records atomically, sends only the event ID to the
standard SQS queue, and marks the record published after SQS acknowledges it.
Failed sends return to pending with exponential backoff and jitter. If SQS
accepts a message and the publisher crashes before MongoDB records success,
the lease can expire and the message can be sent again. Queue processing must
therefore deduplicate by event ID. This handoff provides at-least-once queue
publication, not exactly-once delivery to a webhook endpoint.

## Local checks

Use the replica-set instructions in tenant-access.md. The integration test
checks active subscription matching, payload retrieval and tenant isolation
in a temporary database. It sends no webhooks.
