# Tenant write admission

The authenticated tenant has one shared quota for POST /v1/events and
POST /v1/events/{event_id}/deliveries/{delivery_id}/replay. The default
is 120 requests per UTC minute. Set RELAYFLOW_EVENT_WRITES_PER_MINUTE
(1 to 100000) consistently on every API replica. Key rotation does not
reset a tenant's budget. Requests that reach either route count, including
idempotent retries, invalid event bodies and replay conflicts.

A single document in the rate_limits collection represents one tenant and
minute. Its _id encodes the authenticated tenant ID and UTC minute number.
A majority-acknowledged atomic increment returns the resulting count, and
only counts within the configured budget are admitted. Rejected requests
increment the counter too. The unique _id and duplicate-key recovery
handle concurrent creation. The expires_at single-field TTL index deletes
old buckets after the minute plus two minutes. Cleanup is asynchronous and
never controls when the next bucket opens.

Exceeded quota returns HTTP 429 and Retry-After (whole seconds). If the
database is unavailable the API returns 503 and creates no event or replay.
The limiter runs before event payload decoding or replay mutation, although
authentication and framework-level validation may already have run.

Fixed windows can admit a burst near a minute boundary. API replicas need
synchronized clocks. One MongoDB write per counted request adds load, and
a very busy tenant contends on one document. This is an application quota,
not a network flood defense. Unauthenticated traffic and other routes need
separate ingress controls (for example a gateway or WAF) in production.

Run the index command during setup. The TTL index is also ensured on the
first limited write per process. The real MongoDB test uses 24 concurrent
admissions from two independent clients, a limit of five, tenant isolation,
a new minute, and index inspection.

See MongoDB's documentation on single-document atomicity and TTL indexes:
https://www.mongodb.com/docs/manual/core/write-operations-atomicity/
https://www.mongodb.com/docs/manual/tutorial/expire-data/
