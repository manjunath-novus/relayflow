# Webhook endpoint management

Send the bearer token in the Authorization header. The API derives ownership
from that credential. Do not include credentials in the URL.

## Example registration body

```json
{
  "url": "https://example.com/hooks/orders",
  "event_types": ["order.created", "order.paid"]
}
```

## Contract

| Method and path | Behaviour |
| --- | --- |
| GET /v1/endpoints | Lists active destinations by default. |
| POST /v1/endpoints | Creates an active endpoint and returns 201. |
| POST /v1/endpoints/{endpoint_id}/rotate-secret | Rotates an active endpoint secret and returns it once. |
| GET /v1/endpoints/{endpoint_id} | Reads an owned endpoint, including inactive ones. |
| PUT /v1/endpoints/{endpoint_id} | Replaces both fields on an active endpoint. |
| DELETE /v1/endpoints/{endpoint_id} | Deactivates an owned endpoint. Repeated calls return 204. |

Missing and foreign IDs both return 404. An inactive endpoint cannot be
reactivated by PUT. Invalid configuration returns 422. Backend errors return
503. POST is not idempotent. Each successful call creates a new endpoint.

The endpoints collection uses a generated string _id. Every lookup and change
also filters by tenant_id. The default unique _id index supports those point
lookups. The active predicate on PUT prevents a concurrent edit after deletion.
Concurrent edits to an active endpoint use last-write-wins semantics.

Creating an endpoint requires `RELAYFLOW_WEBHOOK_MASTER_KEY`. The create and
rotate responses reveal the `signing_secret` once and set `Cache-Control:
no-store`; read and list responses omit it. See
[webhook-signatures.md](webhook-signatures.md) for setup and receiver
verification.

## Limits

Supply 1 to 32 distinct dotted event names. Each segment starts with a lowercase
letter and can contain lowercase letters, digits and underscores. Names are
limited to 80 characters. The response sorts subscriptions.

Registration and replacement require an HTTPS DNS hostname on port 443
without credentials, query or fragment. Literal IPs, local hostnames and
trailing dots are rejected. The system resolver has a three-second wait
budget. Every address it returns must pass the public-address checks.
Unsafe or unknown destinations return 422. Temporary resolver errors return
503. No outbound HTTP request occurs during registration.

The [delivery worker](webhook-delivery.md) resolves the hostname again before
each POST and connects to a checked IP with TLS hostname verification.
Set separate network egress restrictions before production use.

## List endpoints

GET /v1/endpoints?event_type=order.paid&limit=10

The response has items and next_cursor. Request the next page with the same
filters plus cursor set to that value. Stop at null. The default limit is 20
and the allowed range is 1 to 100. Set active=false to see disabled records.
The optional event_type matches an exact subscription.

IDs are ordered lexicographically, not by creation time. A cursor is a public
position, never proof of access. Every query uses the authenticated tenant
and a strict greater-than ID range. Each page reads at most limit plus one
matching records. Concurrent changes can affect subsequent pages.

## Install indexes

Run this command after starting the local replica set and rebuilding the API.

    docker compose exec -T api python -m relayflow.indexes

Repeat safely during setup. Keeping index creation outside the application
lifespan allows the API to expose liveness during database outages.

- tenant_endpoint_page uses tenant_id, active and _id for ordinary browsing.
- tenant_event_page adds event_types before _id for subscription filtering.
  This is a multikey index because the subscription field contains an array.

Both indexes cost additional storage and write work. Measure actual query
plans on representative data before claiming performance improvements.

## Verify

Run the opt-in MongoDB suite described in tenant-access.md. The lifecycle test
uses FastAPI TestClient and a temporary database on the local replica set.
It provisions two tenants and verifies ownership, updates and deactivation.
DNS answers are simulated for reproducible tests. The integration test also checks index creation, filtering, pagination and cursor isolation.
