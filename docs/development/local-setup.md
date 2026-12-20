# Local Development

RelayFlow uses Docker Compose to provide a reproducible development
environment with FastAPI and MongoDB.

## Prerequisites

- Docker Desktop with Docker Compose
- Git
- Python 3.12 and uv for host-based development

## Architecture

| Service | Host port | Container port |
|---------|-----------|----------------|
| FastAPI | 8020 | 8000 |
| MongoDB | 27018 | 27017 |

MongoDB runs as a single-node replica set named `rs0` to support
transaction-based development and testing.

## Start the environment

```bash
docker compose up -d --build
```

## Verify container status

```bash
docker compose ps -a
```

Expected service states:

| Service | Expected state |
|---------|----------------|
| api | Healthy |
| mongodb | Healthy |
| mongodb-init | Exited (0) |

The initialization container exits after confirming that MongoDB
has a writable primary.

## API endpoints

- Health: http://127.0.0.1:8020/health
- Swagger UI: http://127.0.0.1:8020/docs
- ReDoc: http://127.0.0.1:8020/redoc

## MongoDB connection

From the host machine:

```text
mongodb://127.0.0.1:27018/relayflow?replicaSet=rs0&directConnection=true
```

From the Docker Compose network:

```text
mongodb://mongodb:27017/relayflow?replicaSet=rs0
```

## Verify replica set

```bash
docker compose exec mongodb mongosh --quiet --eval "db.hello().isWritablePrimary"
```

A healthy writable primary returns `true`.

## View logs

```bash
docker compose logs api
docker compose logs mongodb
docker compose logs mongodb-init
```

## Run automated tests

```bash
uv sync --locked
uv run pytest -v
```

## Stop the environment

```bash
docker compose down
```

The named MongoDB volume persists across container recreation.

## Reset local data

The following command permanently removes the local database volume.
Use it only when a complete database reset is intended.

```bash
docker compose down -v
```

## Security and limitations

- Published ports are bound to the local loopback interface.
- Database authentication is disabled for local development.
- The single-node replica set supports transactions but provides
  no database redundancy or automatic failover.
- Production deployments require appropriate authentication,
  network restrictions and secret management.

## Application Health and Readiness

RelayFlow exposes separate liveness and readiness endpoints.

| Endpoint | Purpose |
|----------|---------|
| GET /health | Application liveness |
| GET /ready | MongoDB connectivity |

### Expected behaviour

| Database state | Liveness | Readiness |
|----------------|----------|-----------|
| Available | 200 | 200 |
| Unavailable | 200 | 503 |
| Recovered | 200 | 200 |

### Database configuration

| Environment variable | Default |
|----------------------|---------|
| RELAYFLOW_MONGODB_DATABASE | relayflow |
| RELAYFLOW_MONGODB_MAX_POOL_SIZE | 20 |
| RELAYFLOW_MONGODB_TIMEOUT_MS | 3000 |

RELAYFLOW_MONGODB_URI controls the MongoDB connection string.

The application creates a shared asynchronous MongoDB client
during startup and releases its resources during shutdown.

### Failure recovery testing

Stop MongoDB:

```bash
docker compose stop mongodb
```

Verify that /health remains available and /ready returns HTTP 503.

Restore MongoDB:

```bash
docker compose start mongodb
```

Once MongoDB becomes available, verify that /ready returns
HTTP 200 without restarting the API.

The readiness endpoint verifies connectivity. It does not verify
database write permissions or transaction capability.