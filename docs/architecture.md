# ModelShip Architecture

ModelShip separates **ML experimentation, governance, and orchestration** (Control Plane + Durable Worker) from **lightweight inference serving** (ONNX Runtime) while persisting operational metadata, RBAC, audit trails, and job state in PostgreSQL 16.

---

## 1. Complete System Architecture

```mermaid
flowchart TB
    subgraph Client["Client Layer"]
        FE["React + TypeScript Console<br/>(frontend/src/*)"]
        CLI["mship Typer CLI & SDK"]
    end

    subgraph Control["Control Plane & Worker (Dockerfile.control_plane)"]
        CP["FastAPI Control Plane (:8001)<br/>modelship.control_plane.app:app"]
        WK["Durable Worker<br/>mship worker run"]
    end

    subgraph Data["Persistence & Artifacts"]
        PG[("PostgreSQL 16<br/>Alembic 0001-0007")]
        ART["ArtifactStore<br/>(.modelship/artifacts)"]
        MLF[("MLflow SQLite<br/>Experiment Tracking")]
    end

    subgraph Serving["Isolated Serving (Dockerfile)"]
        SRV["FastAPI Inference API (:8000)<br/>modelship.serve.app:app<br/>(PyTorch-free, ONNX Runtime)"]
    end

    FE -->|REST /v1/* + Bearer JWT| CP
    CLI -->|SDK / HTTP| CP
    CP --> PG
    CP --> ART
    CP --> MLF
    WK -->|FOR UPDATE SKIP LOCKED| PG
    WK --> ART
    CP -->|Start / Cutover / Stop| SRV
    SRV -->|Predictions & Outcomes| PG
```

---

## 2. Control Plane & Module Boundaries

- **Control Plane (`src/modelship/control_plane/`):**
  - `app.py` / `config.py` / `dependencies.py`: FastAPI factory, `ControlPlaneRequestMiddleware` (body limits, `X-Request-ID`, security headers), CORS, and environment-validated `ControlPlaneSettings`.
  - `routers/`: 12 domain routers (`auth`, `experiments`, `candidates`, `releases`, `exports`, `deployments`, `predictions`, `monitoring`, `rollbacks`, `jobs`, `audit`, `health`).
  - `security/`: Salted Scrypt password hashing, HS256 JWTs, revocable `cp_refresh_sessions`, RBAC (`viewer`, `operator`, `approver`), and PostgreSQL advisory-lock sliding-window rate limiting (`cp_rate_limit_events`).
  - `services/` & `repositories/`: Business orchestration and SQLAlchemy 2.x persistence.
- **Serving Isolation (`src/modelship/serve/`):**
  - Strictly isolated from `torch`, `torchvision`, `mlflow`, `scipy`, `jwt`, and `modelship.control_plane`.
  - Enforces `max_request_bytes`, `max_batch_size`, and `max_image_pixels` (decompression-bomb guard) before image decoding.

---

## 3. PostgreSQL Schema & Migrations (`0001`–`0007`)

| Migration | Tables / Indexes Added | Purpose |
| :--- | :--- | :--- |
| `0001` | `deployments`, `predictions` | Operational deployment records and inference telemetry |
| `0002` | `monitoring_snapshots`, `drift_evaluations`, `ground_truth_labels`, `performance_evaluations`, `monitoring_alerts`, `prediction_outcomes` | Drift, delayed labels, performance, and deduplicated alerts |
| `0003` | `cp_users`, `cp_refresh_sessions`, `cp_audit_logs`, `cp_runs`, `cp_candidates`, `cp_releases`, `cp_promotions`, `cp_exports`, `cp_deployment_packages`, `cp_rollback_authorizations`, `cp_rollbacks` (`uq_cp_rollback_env_in_progress`), `cp_background_jobs` | Control Plane metadata, RBAC, audit trail, rollback, and jobs |
| `0004` | `cp_approval_requests`, `uq_deployments_env_active` | Server-side SoD approvals and single-active-deployment invariant |
| `0005` | `cp_background_jobs` lease/retry/idempotency columns | Durable job queue (`lease_expires_at`, `heartbeat_at`, `idempotency_key`) |
| `0006` | `cp_approval_requests.expires_at` | Time-bounded approval requests |
| `0007` | `cp_rate_limit_events`, `cp_job_metric_counters` | Shared multi-replica rate limiting and job recovery counters |

---

## 4. End-to-End Model Lifecycle

```mermaid
flowchart LR
    T["Train<br/>(PyTorch + Safetensors)"] --> C["Candidate<br/>(Manifest + SHA-256)"]
    C --> G["Quality Gate<br/>(Worker Eval)"]
    G -->|PASS| R["Release<br/>(Ed25519 Signed)"]
    R --> P["Promotion Approval<br/>(Team SoD)"]
    P --> E["ONNX Export &<br/>Deployment Package"]
    E --> D["Deploy<br/>(ONNX Runtime)"]
    D --> M["Monitor<br/>(Drift + Labels + Alerts)"]
    M -->|Degradation| RB["Safe Rollback<br/>(Cutover)"]
```

---

## 5. Durable Background Job Queue & Recovery

```mermaid
stateDiagram-v2
    [*] --> QUEUED: create_job(idempotency_key)
    QUEUED --> RUNNING: claim_next_job(FOR UPDATE SKIP LOCKED)
    RUNNING --> RUNNING: renew_heartbeat()
    RUNNING --> SUCCEEDED: complete_job()
    RUNNING --> QUEUED: fail_or_retry_job() [attempts < max]
    RUNNING --> FAILED: fail_or_retry_job() [attempts == max]
    RUNNING --> QUEUED: recover_expired_leases() [lease expired]
```

- Jobs are persisted in `cp_background_jobs` before `202 Accepted` is returned.
- Workers (`mship worker run`) claim jobs in short transactions, execute handlers outside any open DB transaction, and renew leases via heartbeats.
- Startup recovery errors are logged and retried in the worker recovery loop.

---

## 6. Release Approval & Safe Deployment / Rollback

```mermaid
sequenceDiagram
    participant Op as Operator
    participant Ap as Approver
    participant CP as Control Plane
    participant PG as PostgreSQL
    participant RT as Serving Runtime

    Op->>CP: POST /v1/releases/{id}/promotion-requests
    CP->>PG: Insert cp_approval_requests (requested_by=Op)
    Ap->>CP: POST /v1/releases/{id}/promote (approval_request_id)
    CP->>PG: Verify Ap != Op (SoD) & consume single-use approval
    CP->>RT: Start replacement runtime & check /health/ready
    alt Healthy
        CP->>PG: Mark replacement ACTIVE (uq_deployments_env_active)
        CP->>RT: Stop superseded runtime
    else Startup Failed
        CP->>RT: Keep previous ACTIVE runtime untouched
    end
```

---

## 7. Monitoring & Rollback Flow

```mermaid
flowchart LR
    SRV["Serving API"] -->|prediction_outcomes| PG[("PostgreSQL")]
    LBL["Delayed Ground-Truth Labels"] -->|POST /v1/monitoring/labels| CP["Control Plane"]
    CP --> DRIFT["PSI / KS / Chi-Square Drift"]
    CP --> PERF["Performance Evaluation"]
    DRIFT --> ALERT["Deduplicated Alerts<br/>(monitoring_alerts)"]
    PERF --> ALERT
    ALERT -->|Operator/Approver Decision| RB["Authorized Rollback<br/>(No Auto-Rollback)"]
```

---

## 8. Trust Boundaries & Limitations

- **Trust Boundaries:**
  - Frontend communicates strictly via HTTP `/v1/*` with Bearer JWTs stored in `sessionStorage`.
  - Artifact reads/writes are restricted to validated identifiers under `MODELSHIP_CP_ARTIFACTS_DIR` with symlink traversal protection; raw host paths are stripped from API responses.
  - Production mode (`MODELSHIP_CP_ENVIRONMENT=production`, `MODELSHIP_SERVE_ENVIRONMENT=production`) enforces strong non-placeholder secrets, signed packages, and authenticated monitoring endpoints.
- **Current Architectural Limitation:**
  - Artifact binaries (`.safetensors`, `.onnx`, deployment packages) are stored on local/shared POSIX filesystem storage rather than object storage (S3/GCS).
