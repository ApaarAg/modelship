# ModelShip

**ModelShip** is a developer-first **ML Release Engineering Toolkit** that brings deterministic packaging, cryptographic release governance, isolated ONNX inference serving, drift monitoring, and safe rollback execution to machine learning lifecycles:

`Train → Experiment → Candidate → Quality Gate → Release (Ed25519 Signed) → Approval (SoD) → ONNX Export → Package → Deploy → Predict → Monitor → Alert → Rollback`

ModelShip is designed for user-supplied PyTorch models and datasets rather than a single hardcoded model or dataset (Oxford-IIIT Pets and ResNet18/custom CNNs are included as reference integrations).

---

## Key Capabilities (Milestones 1–12.1)

- **Contracts & Artifact Integrity (M1–M2):** Pydantic v2 contracts, canonical float-free JSON serialization, deterministic SHA-256 hashing (`mship hash`), and manifest validation.
- **Training & Experimentation (M3–M4):** PyTorch training loop with Safetensors checkpoints, MLflow 3 SQLite tracking, configurable optimizers/schedulers/augmentations, and custom architectures (`custom_cnn`, `deeper_cnn`, `bn_dropout_cnn`, `residual_cnn`, `resnet18`).
- **Candidate Packaging & Quality Gates (M5):** Independent candidate verification (`verification_report.json`), preprocessing consistency checks, and thresholded gate evaluation (`PASS` / `FAIL` / `INCOMPLETE`).
- **Release Engineering & Separation of Duties (M6):** Immutable `ReleaseReceipt`, Ed25519 detached signatures with `TrustPolicy` key retirement/revocation, GitHub Artifact Attestations (`gh attestation verify`), and team Separation of Duties (`requested_by != approved_by`).
- **ONNX Export & PyTorch-Free Serving (M7):** PyTorch-to-ONNX export with numerical parity validation, verifiable `DeploymentPackage`, and a lightweight FastAPI + ONNX Runtime server (`modelship.serve.app:app`) strictly isolated from `torch`, `mlflow`, `scipy`, `jwt`, and `modelship.control_plane`.
- **Monitoring, Drift & Alerting (M8):** Bounded Prometheus `/metrics`, PSI/KS/Chi-square input & prediction drift detection, delayed ground-truth label ingestion, performance evaluation, and deduplicated alerts.
- **Control Plane & Governance API (M9–M10.1):** Authenticated FastAPI Control Plane (`modelship.control_plane.app:app`), Scrypt password hashing, HS256 JWTs + revocable refresh sessions (`cp_refresh_sessions`), RBAC (`viewer` / `operator` / `approver`), append-only audit logs (`cp_audit_logs`), and OpenAPI-documented `/v1/*` endpoints for external UI/CLI clients.
- **Durable Worker Queue & Multi-Replica Hardening (M11–M12.1):** PostgreSQL-backed job queue (`SELECT FOR UPDATE SKIP LOCKED`) with leases, heartbeats, exponential-backoff retries, expired-lease recovery (`mship worker run`), atomic PostgreSQL advisory-lock rate limiting (`cp_rate_limit_events`), and DB-backed job Prometheus metrics (`GET /v1/jobs/metrics`).

---

## Technology Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend & API** | Python 3.12, FastAPI, Pydantic v2, Pydantic Settings, Uvicorn, Typer CLI |
| **Frontend** | React 19, TypeScript, Vite, Tailwind CSS, TanStack Query, Recharts |
| **ML & Inference** | PyTorch, Safetensors, MLflow 3, ONNX, ONNX Runtime, Pillow, NumPy |
| **Database & Migrations** | PostgreSQL 16, SQLAlchemy 2.x, Alembic (`0001`–`0007`), Psycopg 3 |
| **Security** | Ed25519 (`cryptography`), HS256 JWT (`PyJWT`), Salted Scrypt, PostgreSQL advisory locks |
| **Client Integration** | OpenAPI 3.1, REST/JSON, Python SDK, Typer CLI |
| **Observability & Containers** | Prometheus, Grafana, Docker, Docker Compose, GitHub Actions CI |

---

## High-Level Architecture

```mermaid
flowchart LR
    UI["React + TypeScript Console<br/>(frontend/)"] -->|HTTP /v1/*| CP["Control Plane API<br/>(FastAPI :8001)"]
    CP -->|SQLAlchemy + Alembic| PG[("PostgreSQL 16<br/>Metadata, RBAC, Jobs, Rate Limits")]
    CP -->|Read/Write| ART["Artifact Storage<br/>(.modelship/artifacts)"]
    WK["Durable Worker<br/>(mship worker run)"] -->|SKIP LOCKED + Leases| PG
    WK -->|PyTorch / Gate Eval| ART
    CP -->|Deploy / Rollback| SRV["Inference Serving API<br/>(ONNX Runtime :8000, PyTorch-free)"]
    SRV -->|Telemetry & Outcomes| PG
    SRV -->|/metrics| PROM["Prometheus & Grafana"]
```

---

## Repository Structure & Responsibilities

- **`backend/`:** Python package (`src/modelship/`), Alembic migrations (`migrations/`), tests (`tests/`), Dockerfiles (`Dockerfile`, `Dockerfile.control_plane`), and Prometheus/Grafana provisioning (`monitoring/`).
  - **Control Plane (`backend/src/modelship/control_plane/`):** Authenticated FastAPI governance/orchestration server (`:8001`).
  - **Durable Worker (`backend/src/modelship/control_plane/jobs/`):** Independent `mship worker run` process using PostgreSQL `SKIP LOCKED`.
  - **Inference Serving (`backend/src/modelship/serve/`):** Lightweight, PyTorch-free ONNX Runtime server (`:8000`).
- **`frontend/`:** React + TypeScript + Vite console connecting to the Control Plane over `/v1/*` and `/health/*`.
- **`docs/`:** System architecture, data flow, scalability, failure recovery, security, API reference, testing, troubleshooting, and ADRs.

---

## Quickstart

### 1. Docker Compose (PostgreSQL 16 + Control Plane + Worker)

```powershell
# Start PostgreSQL 16, Control Plane (:8001), and Durable Worker
docker compose --profile control-plane up -d --build

# Check readiness
curl.exe -s http://127.0.0.1:8001/health/ready
```

Optional monitoring stack (Prometheus `:9090` + Grafana `:3000`, bound to `127.0.0.1`):

```powershell
docker compose --profile monitoring up -d
```

### 2. Native Development Setup (Windows PowerShell)

```powershell
# Backend (from backend/)
Set-Location backend
uv venv --python 3.12
.\.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"

# Verify CLI & environment
mship --help
mship doctor

# Frontend (from frontend/)
Set-Location ..\frontend
npm install
npm run dev
```

Copy `.env.example` to `.env` and configure `MODELSHIP_CP_*` and `MODELSHIP_SERVE_*` variables. Production environments (`MODELSHIP_CP_ENVIRONMENT=production`, `MODELSHIP_SERVE_ENVIRONMENT=production`) fail closed if strong JWT secrets, monitoring tokens, signature verification, or non-placeholder database credentials are missing.

---

## Testing & Verification Commands

```powershell
# Backend tests (from backend/)
Set-Location backend
..\.venv\Scripts\python.exe -m pytest -q -m "not postgres"

# PostgreSQL 16 integration suite (fails if DB is unavailable)
$env:MODELSHIP_REQUIRE_POSTGRES = "1"
$env:MODELSHIP_TEST_POSTGRES_URL = "postgresql+psycopg://modelship:<pw>@127.0.0.1:5432/modelship_test"
..\.venv\Scripts\python.exe -m pytest -q -m postgres

# Lint, formatting & serving import isolation
..\.venv\Scripts\python.exe -m ruff check src tests
..\.venv\Scripts\python.exe -m ruff format --check src tests
..\.venv\Scripts\python.exe -c "import sys, modelship.serve.app; assert not any(m in sys.modules for m in ('torch','torchvision','mlflow','scipy','jwt','modelship.control_plane'))"

# Frontend TypeScript & Vite build (from frontend/)
Set-Location ..\frontend
npm run lint
npm run build
```

---

## Current Status & Known Limitations

- **Verified:** M1–M12.1 backend, Alembic migrations `0001`–`0007`, PostgreSQL `pg_dump`/`pg_restore` parity, multi-worker lease recovery, and Docker Compose builds.
- **Known Limitations:**
  - **Artifact Storage:** Model weights, ONNX exports, and deployment packages are stored on local/shared POSIX filesystem storage (`MODELSHIP_CP_ARTIFACTS_DIR`) rather than object storage (S3/GCS). Multi-node deployments require a shared volume.
  - **Local Benchmarks:** Observed local Docker Compose throughput (`191.5 req/s` on `/health/ready`, `135.2 req/s` on authenticated `/v1/deployments` at 8 concurrent workers) reflects local development hardware, not production capacity targets.

---

## Documentation

- [Architecture Overview](docs/architecture.md)
- [System Design & Interview Q&A](docs/system-design.md)
- [End-to-End Data Flow](docs/data-flow.md)
- [Scalability & Performance](docs/scalability.md)
- [Failure Recovery & Resilience](docs/failure-recovery.md)
- [Security Architecture](docs/security.md)
- [API Reference Overview](docs/api-reference.md) & [Full Route Inventory](docs/api_reference.md)
- [Testing & Verification Guide](docs/testing.md)
- [Troubleshooting & Runbook](docs/troubleshooting.md)
- [Architecture Decision Records (ADRs)](docs/adr/0001-separate-control-plane-and-pytorch-free-serving.md)
- [Control Plane Architecture](docs/control_plane.md)
- [Authentication & Session Security](docs/authentication.md)
- [RBAC Permissions & Separation of Duties](docs/permissions.md)
- [Safe Rollback Execution Engine](docs/rollback_execution.md)
- [Frontend Integration Guide (React + TypeScript)](docs/frontend_integration.md)
- [Data Pipeline Guide](docs/data_pipeline.md)
- [Training Pipeline Guide](docs/training_pipeline.md)
- [Experimentation Framework](docs/experiments.md)
- [Candidates & Quality Gates](docs/candidates_and_gates.md)
- [Release Engineering & Signed Receipts](docs/release_engineering.md)
- [Model Deployment, ONNX Export & FastAPI Serving](docs/deployment_and_serving.md)
- [Monitoring, Observability & Drift Detection](docs/monitoring_and_observability.md)
