# SQS consumer

Run `docker compose up -d --build`, then `docker compose exec -T api python -m relayflow.indexes`.
The worker publishes event IDs. The consumer reads the existing queue with a
three-second long poll and a 30-second visibility timeout. It allows 15 seconds
for MongoDB work. HTTP requests happen separately from this queue operation.

Only the event ID travels through SQS. The consumer looks up the tenant and
recipient IDs on the stored event. A snapshot with zero recipients is valid.
Each delivery uses the event and endpoint IDs as a stable MongoDB primary key.
A majority-acknowledged bulk upsert uses $setOnInsert so a duplicate can
complete a partial batch without resetting any existing delivery.

After persistence the consumer deletes the message using the current receipt
handle. Timeouts, unknown events and malformed references stay unacknowledged.
Expect redelivery after a crash or failed delete. The [local redrive policy](dead-letters.md)
limits each unacknowledged reference to five receives. The local
emulator currently keeps messages in memory, so a restart can lose queued work.

Inspect the local services with `docker compose logs --tail 30 consumer worker`.
Queue tests use a randomly named local queue. Enable RELAYFLOW_TEST_SQS and
RELAYFLOW_TEST_MONGO together to check scheduling and duplicate processing.
