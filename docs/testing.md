# ModelShip Testing & Verification Guide

ModelShip separates fast unit/API tests (`not postgres`) from live PostgreSQL 16 integration tests (`postgres`).

---

## 1. Non-PostgreSQL Suite (Unit, CLI, SDK, Serving, Security)

```powershell
.venv\Scripts\python.exe -m pytest -q -m "not postgres"
```

- Uses isolated temporary directories and SQLite test databases where appropriate.
- Covers contracts, training, candidate gates, Ed25519 signing, ONNX export/parity, serving decompression guards, RBAC, and API workflows (`271 passed`).

---

## 2. PostgreSQL 16 Integration Suite

```powershell
$env:MODELSHIP_REQUIRE_POSTGRES = "1"
$env:MODELSHIP_TEST_POSTGRES_URL = "postgresql+psycopg://modelship:<pw>@127.0.0.1:5432/modelship_test"
.venv\Scripts\python.exe -m pytest -q -m postgres
```

- **Fail-Closed Safety:** Fixtures parse `MODELSHIP_TEST_POSTGRES_URL`, reject non-PostgreSQL URLs, reject URLs matching `MODELSHIP_CP_DATABASE_URL` / `MODELSHIP_SERVE_DATABASE_URL` / `DATABASE_URL` by normalized `(host, port, database)`, and require an explicit test/CI database suffix (`_test`, `-test`, `_ci`, `-ci`, `modelship_ci`) before running any `DROP SCHEMA` cleanup.
- **Required Mode:** `MODELSHIP_REQUIRE_POSTGRES=1` ensures CI fails if PostgreSQL is missing rather than silently skipping (`9 passed`).
- Covers Alembic `0001`–`0007` upgrade/downgrade/re-upgrade, `threading.Barrier` concurrency on `mark_active`, `mark_consumed`, and `claim_execution`, multi-process rate limiting & job metrics, worker crash/lease recovery, and Control Plane restarts.

---

## 3. Code Quality, Isolation, Frontend & Docker Checks

```powershell
# Ruff lint & format
.venv\Scripts\python.exe -m ruff check src tests
.venv\Scripts\python.exe -m ruff format --check src tests

# Serving import isolation (must report [])
.venv\Scripts\python.exe -c "import sys, modelship.serve.app; bad = [m for m in ('torch','torchvision','mlflow','scipy','jwt','modelship.control_plane') if m in sys.modules]; print('ISOLATION_FOUND:', bad); raise SystemExit(1 if bad else 0)"

# Frontend TypeScript & Vite build (from frontend/)
Set-Location frontend; npm run lint; npm run build

# Docker Compose validation & image build (from repo root)
docker compose config --quiet
docker compose --profile control-plane build control-plane worker
```
