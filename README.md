# RelayFlow

[![RelayFlow CI](https://github.com/manjunath-novus/relayflow/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/manjunath-novus/relayflow/actions/workflows/ci.yml)

RelayFlow is a Python webhook delivery service. A client publishes an event once.
RelayFlow stores it, finds matching subscriptions and tracks each HTTPS delivery
independently. If one receiver returns 503 after another has succeeded, only the
failed delivery needs another attempt.

[Run locally](#run-locally) · [Measure ingestion](#local-ingestion-results) ·
[Review failure handling](docs/development/dead-letters.md) ·
[Release checklist](docs/release.md)

## How an event travels

```mermaid
flowchart TD
    Client[Client] -->|POST /v1/events| API[FastAPI]
    API -->|Commit event and outbox| DB[(MongoDB replica set)]
    DB -->|Claim pending record| Pub[Outbox publisher]
    Pub -->|Event ID| Q[SQS or ElasticMQ]
    Q --> Consumer[SQS consumer]
    Q -->|Repeated receive failures| DLQ[Dead-letter queue]
    Consumer -->|Upsert one job per endpoint| DB
    DB -->|Lease due job| Worker[Delivery worker]
    Worker -->|Signed HTTPS POST| Receiver[Receiver]
    Worker -->|Outcome and retry time| DB
```

An HTTP **202 Accepted** means the event and its outbox record committed together.
The client can read the receipt immediately. Publication, scheduling and receiver
acknowledgement happen later. The consumer deletes its queue message only after
the delivery jobs are durable.

| Failure | Recovery |
| --- | --- |
| The client loses its 202 response | Retry with the same tenant, key and payload to recover the original receipt. A changed payload with that key returns 409. |
| The publisher stops after sending to SQS | A later publish can repeat the reference. Stable event and endpoint IDs prevent duplicate jobs. |
| The consumer cannot schedule the event | The reference becomes visible again. A five-receive redrive policy limits repeated failures. |
| A receiver times out or returns 503 | MongoDB stores the next attempt time. The default budget is five claims per delivery with exponential backoff and full jitter. |
| The receiver processes a POST but its response is lost | A later POST can repeat the effect. The receiver should persist `X-RelayFlow-Delivery` atomically with its own change. |

See [delivery leases](docs/development/webhook-delivery.md),
[signature verification](docs/development/webhook-signatures.md) and
[manual replay](docs/development/manual-replay.md).

## Run locally

Use Docker Compose v2 or later. Run these PowerShell commands from a fresh
checkout. The API uses port 8020, MongoDB uses 27018 and ElasticMQ uses 9324.
This example requires no AWS credentials and starts no HTTPS delivery worker.

```powershell
git clone https://github.com/manjunath-novus/relayflow.git
Set-Location relayflow
docker compose up -d --build --wait api elasticmq
docker compose exec -T api python -m relayflow.indexes
$base = "http://127.0.0.1:8020"
Invoke-RestMethod "$base/ready"
```

Expect `ready` and `connected`. Open [Swagger UI](http://127.0.0.1:8020/docs)
for the API schema. The [local setup guide](docs/development/local-setup.md)
covers replica-set initialization and troubleshooting.

### Publish twice and check the receipt

Provision one local tenant. Keep its token private. This example leaves the
new tenant without subscriptions so no outbound webhook can be sent for it.

```powershell
$tenant = docker compose exec -T api python -m relayflow.provision "Local demo" | ConvertFrom-Json
if (!$tenant.api_key) { throw "Tenant provisioning failed." }
$headers = @{ Authorization = "Bearer $($tenant.api_key)" }
$post = @{
    Uri = "$base/v1/events"
    Method = "Post"
    Headers = $headers + @{ "Idempotency-Key" = "order-1042" }
    ContentType = "application/json"
    Body = '{"type":"order.paid","data":{"order_id":"1042"}}'
}
$first = Invoke-RestMethod @post -ErrorAction Stop
$again = Invoke-RestMethod @post -ErrorAction Stop
if (!$first.event_id -or $first.event_id -ne $again.event_id) { throw "Receipt mismatch." }
Invoke-RestMethod "$base/v1/events/$($first.event_id)" -Headers $headers
Remove-Variable -Name @("tenant", "headers", "post")
```

Expect one event ID, `status` equal to `accepted` and `matched_count` equal to 0.
To exercise asynchronous scheduling, start `docker compose up -d --build worker consumer`.
For a real receiver, first configure a persistent signing key and
[register an HTTPS endpoint](docs/development/webhook-endpoints.md), then
publish a new event. Subscriptions are captured at ingestion. Enabling the
[delivery profile](docs/development/webhook-delivery.md) can send all pending
jobs, so review the backlog before starting it.

Use `docker compose stop` to stop local services. MongoDB keeps its volume.
ElasticMQ is in memory and can lose queue contents on restart.

## Local ingestion results

In three trials, **100 requests sharing a key produced one event, one outbox
record and two delivery jobs per trial**. Each trial used two synthetic
subscriptions. Scheduling the same event twice preserved one job per endpoint.

| Local run | Workload | Median requests/s | Median p95 | Median p99 | Events per 100 requests |
| --- | --- | ---: | ---: | ---: | ---: |
| Windows | Unique keys | 106.43 | 96.93 ms | 98.64 ms | 100 |
| Windows | Same key and payload | 149.90 | 114.70 ms | 116.94 ms | 1 |
| Linux | Unique keys | 33.30 | 401.34 ms | 524.07 ms | 100 |
| Linux | Same key and payload | 35.89 | 455.88 ms | 488.58 ms | 1 |

Each host ran three trials per workload with eight concurrent clients,
eight warm-up writes and 100 timed requests per trial. The table reports
the median of each metric across trials. The shared-key rate counts
acknowledgements of the same event. On Windows that workload had higher
throughput and higher tail latency than unique writes.

FastAPI ran in process with local MongoDB. These short runs exclude the
HTTP network hop, SQS and webhook delivery. The machines differ, so the
timings describe each environment and cannot establish a code speedup.

[Method and limits](benchmarks/README.md) · [Windows trials](benchmarks/windows.json) ·
[Linux trials](benchmarks/baseline.json)

## Verify the project

With Python 3.12, uv and the local replica set running, use the following
commands for static checks, the default test suite and a repeatable benchmark.

```powershell
uv sync --locked
uv run ruff format --check src tests benchmarks
uv run ruff check src tests benchmarks
uv run mypy
uv run pytest -q -W error -rs
uv run python -m benchmarks.ingestion
```

The [full test procedure](docs/release.md#run-the-integration-suite) adds
MongoDB transactions, ElasticMQ and a loopback HTTPS receiver. GitHub Actions
also validates the CloudFormation templates and builds the Docker image.

## Operations and deployment

The [AWS foundation](docs/deployment/aws-foundation.md) defines encrypted
queues, an immutable ECR repository and a log group. The [runtime
runbook](docs/deployment/aws-deployment.md) describes four private Fargate
services, TLS ingress, IAM roles, Secrets Manager and CloudWatch alarms.
The templates have been checked offline. A live AWS deployment and production
capacity remain unverified. Creating the runtime can incur charges even with
zero running tasks.

| Topic | Guide |
| --- | --- |
| Tenant keys and quotas | [Tenant access](docs/development/tenant-access.md) · [Rate limiting](docs/development/rate-limiting.md) |
| Event acceptance | [API contract](docs/development/event-ingestion.md) · [Transactional outbox](docs/development/outbox-sqs.md) |
| Delivery state | [Consumer](docs/development/sqs-consumer.md) · [Monitoring](docs/development/monitoring.md) |

## Webhook console

Start the API and run the index command in [Run locally](#run-locally). Open
[the console](http://127.0.0.1:8020/console) in a current browser. FastAPI
serves the HTML, CSS and JavaScript directly. The UI has no Node build step.

- Demo mode uses fictional data and simulates outcomes in memory. Reload to reset.
- Choose **Connect API** and enter a tenant key on your trusted local server or
  over HTTPS. Use only the key, without the Bearer prefix. Reload or disconnect
  to clear the tab. Use a fresh test tenant when exploring the console.
- Publish an event, view its receipt and inspect the jobs for each destination.
  Unmatched events have no jobs. Refresh for updated results. Real replay can
  repeat receiver side effects. Check the receiver before confirming.
- Use **Endpoints** to list and register public HTTPS destinations. Registration
  requires [signing configuration](docs/development/webhook-endpoints.md).
  Save the one-time signing secret securely before closing the dialog.

The authenticated GET /v1/events feed returns up to 100 recent events (default
50), ordered by creation time and ID, with current delivery counts. The two
database reads can observe different instants during concurrent work. Charts
filter the latest 100 events by acceptance time, with local time labels. Job
counts can exceed event counts when multiple endpoints match. Use **Find by
ID** for older events. Payloads are fetched only when opening a receipt.
