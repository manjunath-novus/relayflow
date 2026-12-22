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
| POST /v1/endpoints | Creates an active endpoint and returns 201. |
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

## Limits

Supply 1 to 32 distinct dotted event names. Each segment starts with a lowercase
letter and can contain lowercase letters, digits and underscores. Names are
limited to 80 characters. The response sorts subscriptions.

Registration accepts HTTPS on port 443 with no embedded credentials, query or
fragment. This is syntax validation only. It stores configuration without DNS
lookups or HTTP delivery. Before enabling delivery, validate the destination
and resolved addresses at connection time and enforce redirect restrictions.

## Verify

Run the opt-in MongoDB suite described in tenant-access.md. The lifecycle test
uses FastAPI TestClient and a temporary database on the local replica set.
It provisions two tenants and verifies ownership, updates and deactivation.
