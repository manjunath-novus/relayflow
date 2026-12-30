# Release checklist

This checklist covers a source release of RelayFlow. Publishing a tag, pushing
a container and provisioning AWS resources are separate decisions. The checks
below use local services and GitHub Actions.

## Run the integration suite

Start from the repository root with Python 3.12, uv, Docker Compose and
OpenSSL available. The HTTPS test uses a temporary certificate and a
loopback server. Keep the delivery profile off.

```powershell
uv sync --locked
docker compose up -d --no-recreate --wait mongodb elasticmq
docker compose run --rm --no-deps mongodb-init
uv run python -m relayflow.local_dlq
$previousMongo = $env:RELAYFLOW_TEST_MONGO
$previousSqs = $env:RELAYFLOW_TEST_SQS
try {
    $env:RELAYFLOW_TEST_MONGO = "1"
    $env:RELAYFLOW_TEST_SQS = "1"
    uv run pytest -q -W error -rs
    if ($LASTEXITCODE) { throw "Integration tests failed." }
}
finally {
    $env:RELAYFLOW_TEST_MONGO = $previousMongo
    $env:RELAYFLOW_TEST_SQS = $previousSqs
}
```

Stop on a failed command. Verify the local queue has a five-receive redrive
policy. Inspect any skipped tests, including missing OpenSSL or a nonstandard
MongoDB port. See [local queue recovery](development/dead-letters.md)
before changing existing queues. The tests use disposable databases and
temporary queues. No outbound receiver credentials are needed.

## Check the deployable artifact

Run the same schema and image checks as [CI](../.github/workflows/ci.yml).
The build may download dependencies and base images. It does not push the
result to a registry.

```powershell
uvx --from cfn-lint==1.64.0 cfn-lint -r us-east-1 --non-zero-exit-code error -t infra/aws/foundation.json infra/aws/runtime.json
docker build --platform linux/amd64 -t relayflow:ci .
docker run --rm --network none --entrypoint python relayflow:ci -c "import relayflow.main, relayflow.outbox, relayflow.consumer, relayflow.delivery, relayflow.indexes"
```

## Decide whether to release

- [ ] Review [unreleased changes](../CHANGELOG.md) against the previous tag
      or the initial commit for the first release. Verify the package version.
- [ ] Review formatting, lint, strict typing, the integration suite, schema
      checks and Docker smoke test for the exact commit on main.
- [ ] Repeat the [local demo](../README.md#run-locally) with an isolated tenant.
      Confirm the same key and event return the same event ID.
- [ ] Run the [benchmark](../benchmarks/README.md) and compare the event,
      outbox and job counts before comparing latency on equivalent hardware.
- [ ] Check the diff for secrets, real receiver URLs and local output.
      Record the commit SHA, test result and known limitations in the release notes.

## Known limitations and rollback

Local MongoDB has one replica-set member. ElasticMQ loses its in-memory
state on restart. A successful test run does not establish a production
throughput target or verify permissions and routing inside a live VPC.

Queue processing is at least once. A receiver can observe a duplicate if a
worker loses its lease after a successful POST. Use the delivery ID to
deduplicate. Preserve completed jobs and check attempt history before
[replaying a failure](development/manual-replay.md).

For a source regression, reproduce it at the recorded SHA and revert the
offending change through a reviewed PR. For a future ECS rollout, use the
[deployment runbook](deployment/aws-deployment.md) and a known-good image
digest. A service rollback cannot undo webhook side effects or data writes.
