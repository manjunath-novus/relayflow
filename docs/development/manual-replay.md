# Manual delivery replay

Replay requests a new delivery attempt cycle for one failed endpoint delivery.
It does not republish the event or create deliveries for other endpoints.

## Request

```powershell
$headers = @{ Authorization = "Bearer $env:RELAYFLOW_API_KEY" }
$eventId = "evt_..."
$deliveryId = "dlv_..."
Invoke-RestMethod -Method Post `
  -Uri "http://127.0.0.1:8020/v1/events/$eventId/deliveries/$deliveryId/replay" `
  -Headers $headers
```

A successful request returns `202 Accepted` with the same delivery ID, status
`pending` and its incremented `replay_count`. The delivery worker discovers it
through MongoDB polling. No SQS message is needed for an existing delivery.

## Guardrails and history

The API scopes both the event and delivery lookup to the authenticated tenant.
Missing and foreign records both return 404. A delivery in any state other
than `failed` returns 409. MongoDB atomically changes only a failed job to
pending, resets its current-cycle claim count, and increments replay_count.
Concurrent replay requests therefore produce one accepted request and one
conflict.

The stable delivery ID is preserved. The worker appends later attempts to the
existing history. Each history item includes its replay_count so repeated
attempt numbers are distinguishable across cycles. The original event and
endpoint subscription snapshot remain unchanged. If the endpoint was edited,
rotated or deactivated, the worker can skip this replay as it does any stale
delivery. Fix the endpoint and publish a new event when a snapshot is stale.

Receivers should deduplicate by `X-RelayFlow-Delivery`. A timeout can occur
after the receiver has applied an event, so replaying an apparently failed job
may repeat the POST with the same ID. Replaying does not bypass the worker's
configured retry limit; a new failure can be replayed again after it becomes
terminal.

## Verification

The opt-in MongoDB test exercises concurrent requests, tenant isolation, the
failed-only rule, attempt-count reset, replay counters and preserved attempt
history. API tests check the response and 404/409 behavior.
