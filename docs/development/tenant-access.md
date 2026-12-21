# Tenant provisioning and identity

Use the operator CLI on a trusted machine with database access. Never publish
MongoDB or the development API on the internet. Use TLS outside loopback.
Every invocation creates a new tenant, even if the display name is reused.
The CLI writes the complete key to standard output once. Do not log or share it.

## Local verification in PowerShell

Start MongoDB with the Compose setup. From the repository root run

    docker compose up -d --build
    $demo = uv run python -m relayflow.provision "Local demo" | ConvertFrom-Json
    $headers = @{Authorization = "Bearer $($demo.api_key)"}
    Invoke-RestMethod http://127.0.0.1:8020/v1/tenants/me -Headers $headers
    Remove-Variable demo, headers

The response contains the name, tenant ID and public key ID. Missing, unknown,
disabled or malformed credentials receive 401. Driver failures receive 503.
Health probes remain public. The API ignores tenant IDs supplied in request
headers or query parameters. Future resource queries must also filter by
the authenticated tenant ID.

## Data model

A transaction inserts one tenant and one credential. Each collection uses
MongoDB's unique _id index for lookups. The key ID is a random public selector.
Only a SHA-256 digest of the full token is stored. The secret has 32 random
bytes. This design assumes machine-generated secrets, never user passwords.
A stolen bearer token grants access. Keep the original in a secret manager.

## Local integration test

The default suite uses doubles for MongoDB. To test real transactions,
use the local replica set on port 27018. The opt-in test creates a unique
rf_test_ database and drops only that database when finished.

    $env:RELAYFLOW_TEST_MONGO = "1"
    try { uv run pytest -q -W error } finally { Remove-Item Env:RELAYFLOW_TEST_MONGO }

The test forces a duplicate key ID and checks that MongoDB rolls back the
tenant insert. It also verifies that disabling one key leaves the other valid.

## Rotate or revoke the current key

Only the current bearer can change its own credential. Use the public key ID
from GET /v1/tenants/me in the path. Never put a token in a URL or log.

- POST /v1/api-keys/{key_id}/rotate returns 200 with key_id and api_key.
  Capture the response privately. The key ID stays the same. The secret
  changes immediately, with no overlap. Only the new token will authenticate.
- DELETE /v1/api-keys/{key_id} returns 204 with no body. Revocation clears
  the digest and disables the record. Revoking the only key ends access.
- Missing or invalid tokens return 401. A different key ID returns 404.
  An already authenticated request that loses a race returns 409. A request
  arriving after the change will instead fail authentication with 401.

Each write matches the authenticated tenant ID, key ID, active flag and
previous digest together. MongoDB checks that condition as it updates one
document. No extra index is needed because the unique key ID narrows the
search to one record.

A lost rotation response or a timeout after the write can leave the caller
without a usable credential. Do not blindly retry. This release has no
self-service recovery or separate key administrator. Use disposable local
tenants for demonstrations. A stolen bearer can rotate or revoke its own key.
Already authorized requests may finish after revocation.

CI runs both transaction and concurrent key tests against a fresh replica set.
Use the local integration test command above to run the same suite manually.
