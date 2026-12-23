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

Each accepted POST creates a new event. Avoid retrying ambiguous writes until
idempotency support is available.

## Local checks

Use the replica-set instructions in tenant-access.md. The integration test
checks active subscription matching, payload retrieval and tenant isolation
in a temporary database. It sends no webhooks.
