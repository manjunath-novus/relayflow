# Queue failures and HTTP delivery failures

An event reference can represent many recipients. The consumer deletes that
reference after the delivery jobs are durable. Each job then has its own
independent HTTP retry budget in MongoDB.

| Failure | Where to look | What to do |
| --- | --- | --- |
| Invalid message, unknown event or repeated scheduling error | relayflow-events-dlq | Investigate consumer errors and the stored event before any redrive. |
| Transient HTTP failure with claims left | Delivery with status retrying | Inspect next_retry_at and the latest HTTP result. |
| Transient failure at the limit or expired final lease | Failed delivery with exhausted set | Check for a receiver-side commit before considering replay. |
| Permanent HTTP failure | Failed delivery with exhausted false | Check the receiver, certificate or subscription. |

An unavailable database can also send valid references to the DLQ. Monitor
that queue and fix the cause before any replay. No automatic replay is enabled.
Local ElasticMQ keeps messages in memory. Restarting it can lose both queues,
including events already marked published in MongoDB.

## Local setup

A fresh ElasticMQ 1.7.1 reads infra/elasticmq/elasticmq.conf. For a running
Day 7 instance, use the following host commands to add a missing policy in
place and verify it. Leave the delivery profile off for testing.

```powershell
uv run --locked python -m relayflow.local_dlq --configure
uv run --locked python -m relayflow.local_dlq
```

The helper sends unsigned requests only to 127.0.0.1:9324. It never consumes
messages. It checks the target ARN and maxReceiveCount and rejects conflicting
policies. A successful inspection prints an approximate visible count.
The sole configured source is relayflow-events and its DLQ is
relayflow-events-dlq. The receive limit is 5 and visibility is 30 seconds.
Movement requires a subsequent receive. There is no fixed time-to-DLQ promise.

The opt-in SQS test creates a temporary queue pair, passes a malformed
reference through the consumer five times, releases visibility between receives,
then checks the original body in the DLQ. CI separately checks the policy on
the configured queue. No AWS resources are created. For AWS, provision both
standard queues in one account and Region with a redrive policy, restrict
source access, set longer DLQ retention and alert on visible DLQ messages.
See [Amazon SQS guidance](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html).

## Tenant investigation

Use the event owner's bearer token. Never paste credentials into issues or logs.

- GET /v1/events/{event_id}/deliveries?exhausted_only=true returns exhausted
  recipients with the usual limit and cursor. Keep the filter when paging.
- GET /v1/events/{event_id}/deliveries/{delivery_id}/attempts returns delivery_id,
  total attempts, exhausted and items in completion order. Each item contains
  the attempt number, start and finish times, outcome, optional HTTP status,
  reason and next retry time. Missing and foreign deliveries return 404.

Each claim counts even if a worker dies before writing a result. The history
contains only committed outcomes. Legacy outcomes can lack a claim number
and start time. Payloads, credentials, URLs and lease tokens are excluded.
HTTP failures never requeue a previously acknowledged event reference.
