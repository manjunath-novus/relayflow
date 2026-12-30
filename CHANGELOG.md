# Changelog

## Unreleased

### Event intake and access

- Provision tenants and rotate or revoke API keys. Tenant credentials scope
  endpoint management, event lookup and delivery history.
- Accept authenticated events with a per-tenant quota, optional idempotency
  keys and a transaction that commits the event and outbox record together.

### Delivery and recovery

- Publish event references to SQS, isolate unprocessed references in a
  dead-letter queue and schedule a stable job for each matching endpoint.
- Sign HTTPS deliveries, validate destinations and retry transient failures
  with bounded backoff. Track attempt history and replay a single failed job.
- Emit structured operational metrics for the queue and delivery workers.

### Operations and verification

- Provide a Compose development stack with a MongoDB replica set and ElasticMQ.
- Define the [AWS foundation](docs/deployment/aws-foundation.md) and
  [Fargate runtime](docs/deployment/aws-deployment.md) in CloudFormation.
  These templates have not been validated through a live deployment.
- Add an [ingestion benchmark](benchmarks/README.md) with recorded trials
  and tests for duplicate scheduling under active and completed deliveries.

See the [release checklist](docs/release.md) for verification and rollback.
