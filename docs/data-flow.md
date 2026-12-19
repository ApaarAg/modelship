# ModelShip End-to-End Data Flow

This document traces how data, artifacts, metadata, and telemetry move through ModelShip from training to rollback.

---

## 1. End-to-End Data & Artifact Flow

```mermaid
flowchart LR
    DS["Dataset Manifest<br/>(.modelship/data)"] --> TR["Training<br/>(PyTorch + Safetensors)"]
    TR --> MLF[("MLflow SQLite<br/>Metrics & Params")]
    TR --> CAND["Candidate Bundle<br/>(manifest + verification_report)"]
    CAND -->|POST /v1/candidates/:id/evaluate| JOB[("cp_background_jobs<br/>QUEUED")]
    JOB -->|SKIP LOCKED| WK["Worker<br/>(mship worker run)"]
    WK -->|Gate PASS| REL["Release + Ed25519 Receipt<br/>(SHA-256 + TrustPolicy)"]
    REL -->|SoD Approval| EXP["ONNX Export +<br/>DeploymentPackage"]
    EXP --> SRV["Serving API (:8000)<br/>(ONNX Runtime)"]
    SRV -->|Async / Fail-Closed| PG[("PostgreSQL<br/>predictions & outcomes")]
    LBL["Delayed Ground Truth"] -->|POST /v1/monitoring/labels| PG
    PG --> MON["Drift & Performance<br/>+ Alerts"]
```

---

## 2. Stage-by-Stage Inputs, Outputs & Persistence

| Stage | Input | Processing | Output / Storage |
| :--- | :--- | :--- | :--- |
| **1. Training** | Dataset splits + `TrainConfig` | PyTorch train/val loop | `.safetensors` weights + MLflow run |
| **2. Candidate & Gate** | `run_id` + `gate` dataset | Worker evaluates accuracy/loss vs thresholds | `cp_candidates` + `verification_report.json` |
| **3. Release & Sign** | `candidate_id` (`PASS`) + Ed25519 key | Canonical float-free JSON receipt + signature | `cp_releases` + signed `release_receipt.json` |
| **4. Promotion Approval** | `release_id` + target `environment` | Server SoD check (`approver != requester`) | `cp_approval_requests` (consumed) + `cp_promotions` |
| **5. Export & Package** | `release_id` + sample input | PyTorch → ONNX + numerical parity check | `cp_exports` + `cp_deployment_packages` |
| **6. Deploy & Serve** | `package_id` + `persistence_mode` | Verify digest/signature; start ONNX Runtime | `deployments` (`uq_deployments_env_active`) + HTTP `/v1/predict` |
| **7. Predict & Monitor** | Image/tensor batch + delayed labels | Bounded preprocessing + PSI/KS/Chi-square | `predictions`, `prediction_outcomes`, `drift_evaluations`, `monitoring_alerts` |
| **8. Rollback** | Target `release_id` + approval | Start replacement & verify `/health/ready` first | `cp_rollbacks` + new `ACTIVE` deployment |

---

## 3. PostgreSQL vs. Filesystem Split

- **Stored in PostgreSQL (`0001`–`0007`):** Users, refresh sessions, audit logs, experiment/candidate/release/export/package/deployment/rollback metadata, SHA-256 digests, `artifact://<kind>/<id>` URIs, durable jobs, rate-limit events, and monitoring telemetry.
- **Stored on Filesystem (`MODELSHIP_CP_ARTIFACTS_DIR`):** Model checkpoints (`.safetensors`), ONNX graphs (`.onnx`), deployment package directories, signed receipts, and trust policy files.
- **Security Rule:** Host filesystem paths are stripped/scrubbed from Control Plane API responses (`artifact://` URIs only), and `ArtifactStore` enforces identifier regex validation plus symlink containment checks.
