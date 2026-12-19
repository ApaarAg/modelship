# ModelShip Control Plane Architecture

The **ModelShip Control Plane** (`modelship.control_plane`) exposes ModelShip's full M1–M9 ML Release Engineering lifecycle over authenticated, versioned REST APIs (`/v1/...`) backed by PostgreSQL and the bounded `ArtifactStore`.

## Core Separation of Concerns

```text
React + TypeScript Frontend
          │  HTTP / JSON + JWT Bearer Auth
          ▼
ModelShip Control Plane (uvicorn modelship.control_plane.app:app, port 8001)
   ├── Security (Scrypt passwords, HS256 JWTs, revocable sessions, RBAC, rate limits, audit logs)
   ├── Control-Plane PostgreSQL tables (0003_control_plane_tables)
   ├── Bounded ArtifactStore (artifact://runs|candidates|releases|exports|deployments/<id>)
   └── SDK / Engine Orchestration (candidates, quality gates, releases, ONNX export, deploy, monitoring, rollback)
          │
          ▼
Lightweight Inference Runtime (uvicorn modelship.serve.app:app, port 8000)
   ├── PyTorch-free, MLflow-free, SciPy-free, PyJWT-free, Control-Plane-free
   ├── Executes verified ONNX packages only
   └── Persists prediction metadata/outcomes, snapshots, and Prometheus /metrics
```

### Why Separate Services?

1. **Inference stays minimal and isolated**: `requirements-serve.txt` and `Dockerfile` contain only ONNX Runtime, FastAPI, SQLAlchemy, PostgreSQL drivers, Pillow, and Prometheus client — zero training or orchestration dependencies.
2. **Metadata lives in PostgreSQL, binaries stay in artifact storage**: Safetensors checkpoints, ONNX models, signed release receipts, and deployment bundles remain under `MODELSHIP_CP_ARTIFACTS_DIR` behind `ArtifactStore`, referenced externally only via logical `artifact://<kind>/<id>` URIs (host paths are never returned over HTTP).
3. **Immutable Receipts & Trust Policy Preserved**: Release receipts (`receipt.json`), Ed25519 signatures (`signature.json`), and trust policy rules (`trust_policy.json`) are enforced identically across CLI and HTTP APIs.

## Database & Migrations

Control Plane tables are managed through Alembic revisions `0003_control_plane_tables`, `0004_control_plane_sod_and_active_deployment`, and `0005_durable_job_queue` (`migrations/versions/0003_control_plane_tables.py`, `0004_control_plane_sod_and_active_deployment.py`, `0005_durable_job_queue.py`), building cleanly atop `0001_deployments_and_predictions` and `0002_monitoring_tables`:

- Auth, Approvals & Audit: `cp_users`, `cp_refresh_sessions`, `cp_approval_requests`, `cp_audit_logs`
- Catalog & Lifecycle Metadata: `cp_models`, `cp_experiment_runs`, `cp_candidates`, `cp_releases`, `cp_promotions`, `cp_exports`, `cp_deployment_packages`
- Active State & Rollback Execution: `deployments` (`uq_deployments_env_active` single active row per environment), `cp_rollback_records` (`uq_cp_rollback_env_in_progress`), `cp_background_jobs`

Run migrations:

```bash
DATABASE_URL="$MODELSHIP_CP_DATABASE_URL" alembic upgrade head
```

## PostgreSQL 16 Integration Tests

Tests marked `@pytest.mark.postgres` in `tests/control_plane/test_postgres_integration.py` require a real PostgreSQL 16 instance (verifying `0001`–`0004` migrations, `uq_deployments_env_active`, `uq_cp_rollback_env_in_progress`, `WITH FOR UPDATE` locking, concurrent activation/claim races, and FK enforcement that SQLite cannot exercise).

- **Local execution**: Set `MODELSHIP_TEST_POSTGRES_URL` to a dedicated test database (never development or production) and run `pytest -m postgres -v`. Before connecting or resetting the `public` schema, the fixture validates that the URL is PostgreSQL, uses a dedicated test database name (`modelship_ci`, `*_test`, `*-test`, `*_ci`, `*-ci`, `test_*`, or `ci_*`), and does not match the normalized host/port/database of `MODELSHIP_CP_DATABASE_URL`, `MODELSHIP_SERVE_DATABASE_URL`, or `DATABASE_URL`.
- **Strict mode / CI**: Set `MODELSHIP_REQUIRE_POSTGRES=1` so missing, invalid, unreachable, or skipped `@pytest.mark.postgres` tests fail the pytest session instead of skipping. GitHub Actions runs `pytest -m postgres -v` against a `postgres:16-alpine` service container before `pytest -q -m "not postgres"`.

## Running Locally & With Docker

### Local Development

```bash
cp .env.control_plane.example .env
# Apply migrations and bootstrap an initial approver account using CLI or AuthService
uvicorn modelship.control_plane.app:app --host 127.0.0.1 --port 8001
```

### Docker Compose Profile

```bash
docker compose --profile control-plane up -d --build
```

## Configuration (`MODELSHIP_CP_*`)

| Variable | Default | Production Requirement | Purpose |
| :--- | :--- | :--- | :--- |
| `MODELSHIP_CP_ENVIRONMENT` | `development` | `staging` or `production` | Activates strict security validation |
| `MODELSHIP_CP_DATABASE_URL` | `None` | Required | SQLAlchemy PostgreSQL URL |
| `MODELSHIP_CP_JWT_SECRET` / `_FILE` | Ephemeral in dev | Required, min 32 chars | HMAC-SHA256 signing key |
| `MODELSHIP_CP_CORS_ORIGINS` | `["http://localhost:5173"]` | Explicit origins only | Wildcards (`*`) rejected with credentials |
| `MODELSHIP_CP_MAX_REQUEST_BYTES` | `2097152` (2 MiB) | Configurable | Middleware JSON body size cap |
| `MODELSHIP_CP_JOB_MAX_WORKERS` | `2` | 1–16 | Worker pool for async gate jobs |
| `MODELSHIP_CP_AUTHORIZATION_POLICY_MODE` | `team` | `team` (or explicit `solo`) | Server-enforced SoD policy (unoverrideable by API clients) |
| `MODELSHIP_CP_REQUIRE_DISTINCT_APPROVER` | `true` | `true` in `team` mode | Requires `approved_by != requested_by` on promotions & rollbacks |

## Operational & Durability Limitations

- **Durable Job Queue & Independent Workers**: `POST /v1/candidates/{candidate_id}/evaluate` (`async_mode=True`) validates the payload against `CandidateGateJobPayload`, persists a `QUEUED` row in `cp_background_jobs`, and returns `202 Accepted` without executing work inside the API process. Independent worker processes (`mship worker run`, or `docker compose --profile control-plane up -d worker`) claim jobs atomically via PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED`, renew heartbeats/leases, recover expired leases, and retry with exponential backoff up to `max_attempts` (at-least-once semantics; job handlers must be idempotent). API restarts never abort queued or running worker jobs. Job queue metrics are exposed with bounded labels at `GET /v1/jobs/metrics`.
- **Shared Multi-Replica Rate Limiting**: The sliding-window rate limiter (`cp_rate_limit_events`) uses PostgreSQL transaction-scoped advisory locks (`pg_advisory_xact_lock(hashtext(:key))`) for atomic enforcement across multiple Control Plane replicas and fails closed (`HTTP 503`) on database outage.
- **Artifact Access Rules**: Only safe identifiers (`[A-Za-z0-9][A-Za-z0-9._-]{0,127}`) resolved strictly under `MODELSHIP_CP_ARTIFACTS_DIR` are accepted. Host filesystem paths are stripped/scrubbed before serialization, and raw weight/ONNX binaries are never served over Control Plane JSON endpoints.

## Production Operations: Backup, Restore & Secret Rotation

### PostgreSQL Backup & Restore

```bash
# Create custom-format backup
docker compose exec -T postgres pg_dump -U modelship -d modelship_deploy -F c -f /tmp/modelship_backup.dump

# Restore into an isolated target database
docker compose exec -T postgres psql -U modelship -d postgres -c "CREATE DATABASE modelship_restore_verify OWNER modelship;"
docker compose exec -T postgres pg_restore -U modelship -d modelship_restore_verify --no-owner /tmp/modelship_backup.dump
```

### Secret & Signing-Key Rotation

- **JWT Secret**: Update `MODELSHIP_CP_JWT_SECRET` (or `MODELSHIP_CP_JWT_SECRET_FILE`) with a new >=32-character high-entropy secret and restart Control Plane replicas; existing access tokens expire within `MODELSHIP_CP_ACCESS_TOKEN_TTL_SECONDS` (default 900s).
- **Ed25519 Signing Keys**: Retire old keys in `trust_policy.json` (preserving historical verification) or revoke compromised keys before issuing new release signatures.

### Verification Commands

```bash
# Non-PostgreSQL unit & API suite
pytest -q -m "not postgres"

# PostgreSQL 16 integration suite (fails if DB is unavailable)
MODELSHIP_REQUIRE_POSTGRES=1 MODELSHIP_TEST_POSTGRES_URL="postgresql+psycopg://modelship:<pw>@127.0.0.1:5432/modelship_test" pytest -q -m postgres
```
