# Local outbox and SQS publisher

The `worker` service reads committed outbox records and publishes an event ID
to the local ElasticMQ SQS-compatible queue. It does not send HTTP requests to
webhook destinations. AWS resources are not needed for local development.

## Start the services

```powershell
docker compose up -d --build
docker compose exec -T api python -m relayflow.indexes
docker compose ps
docker compose logs worker --tail 50
```

The publisher runs continuously. A MongoDB outbox record changes from
`pending` to `publishing` while leased, then to `published` after SQS accepts
the message. Temporary queue errors return the record to `pending` with a
retry time. A worker restart makes expired leases available again.

## Test the adapter and publisher

The default suite uses a Botocore stub. The integration checks use a fresh
queue on 127.0.0.1:9324 and a temporary database on the local replica set.
Compose injects dummy AWS credentials into the worker. Pytest supplies its
own credentials. Keep AWS variables out of RelayFlow's strict .env file.
With the services running, run both checks in PowerShell.

```powershell
$env:RELAYFLOW_TEST_SQS = "1"
$env:RELAYFLOW_TEST_MONGO = "1"
try {
    uv run pytest -v tests/integration/test_sqs_local.py -W error
}
finally {
    Remove-Item Env:RELAYFLOW_TEST_SQS, Env:RELAYFLOW_TEST_MONGO
}
```

## Delivery semantics

The outbox lease prevents two live publishers from owning the same record at
once. A lease can expire while a slow or interrupted send is still in flight.
SQS may also accept a message before the publisher loses the response. In
either case the record can be published more than once. Consumers must treat
the event ID as an idempotency key. The SQS publisher uses a standard queue,
which also has at-least-once delivery semantics.

Messages contain only the event ID. The [consumer](sqs-consumer.md) expands
each reference into durable jobs. The [delivery worker](webhook-delivery.md)
handles outbound HTTPS separately. See [local redrive](dead-letters.md) for unprocessed references.
