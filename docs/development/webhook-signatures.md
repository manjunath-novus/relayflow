# Webhook signatures

RelayFlow signs every outbound delivery with an endpoint-specific HMAC-SHA256
key. The receiver verifies the signature against the exact request body bytes
before parsing or applying the event.

## Request headers and signed message

Every delivery includes:

- `X-RelayFlow-Delivery`: stable delivery ID for receiver-side deduplication.
- `X-RelayFlow-Timestamp`: Unix time in whole seconds.
- `X-RelayFlow-Signature`: `v1=` followed by a lowercase hexadecimal HMAC.

The signed message is the ASCII timestamp, a period byte, then the exact UTF-8
JSON request body. The receiver should reject timestamps more than 300 seconds
from its current time and compare signatures with a constant-time function.
Verify bytes before JSON decoding; whitespace changes produce a different
signature.

```python
import hashlib
import hmac

expected = "v1=" + hmac.new(
    endpoint_secret,
    timestamp.encode("ascii") + b"." + raw_body,
    hashlib.sha256,
).hexdigest()
valid = hmac.compare_digest(expected, supplied_signature)
```

The secret returned by the API is `whsec_` plus URL-safe Base64 key bytes.
Decode the part after the prefix to get `endpoint_secret`.

## Create and rotate a secret

Set the same `RELAYFLOW_WEBHOOK_MASTER_KEY` on the API and delivery services.
Generate a local value in PowerShell:

```powershell
$bytes = [byte[]]::new(32)
[System.Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
$env:RELAYFLOW_WEBHOOK_MASTER_KEY = [Convert]::ToBase64String($bytes)
```

For local Compose, put the generated value in `.env` (which is ignored by
Git), then recreate the API and delivery services. The setting must contain at
least 32 UTF-8 bytes. Do not commit or log it.

`POST /v1/endpoints` returns the new endpoint's `signing_secret` once. The
response has `Cache-Control: no-store`. Endpoint GET and list responses never
return it. Keep the secret in your receiver's secret manager.

Rotate an active endpoint with:

```powershell
$headers = @{ Authorization = "Bearer $env:RELAYFLOW_API_KEY" }
Invoke-RestMethod -Method Post `
  -Uri "http://127.0.0.1:8020/v1/endpoints/$endpointId/rotate-secret" `
  -Headers $headers
```

Save the returned secret immediately and update the receiver. The old secret
stops validating as soon as rotation commits. Rotation also changes the
endpoint revision, so already accepted but not yet sent events for that
endpoint are skipped by the worker. Publish a new event after the receiver is
ready with the new secret.

MongoDB stores a random per-endpoint salt and revision, never the derived
secret. Endpoint keys are derived from the configured master key, endpoint ID
and salt. Protect and back up the master key; changing it without a keyring
migration changes every derived key and makes existing receiver secrets
invalid. A managed, versioned master-key rotation workflow is future work.

## Local verification

`tests/unit/test_signatures.py` covers key separation, deterministic derivation,
raw-body integrity, timestamp freshness and constant-time verification. The
opt-in HTTPS integration test verifies the received headers against the exact
body sent by the delivery worker.
