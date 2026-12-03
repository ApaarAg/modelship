# ModelShip

**ModelShip** is an open-source ML Release Engineering Toolkit for managing the ML model release lifecycle:

`Train → Package → Validate → Release → Deploy → Monitor → Rollback`

## Implemented Milestones

- **Milestone 1 (Project Foundation):** `src/modelship` layout, `ModelShipConfig`, structured logging, `ModelShipError` hierarchy, `mship doctor`, `mship version`.
- **Milestone 2 (Core Contracts & Artifact Integrity):** Pydantic 2 contracts, restricted canonical JSON, deterministic SHA-256 hashing (`mship hash`), candidate manifest verification (`mship candidate validate`).
- **Data Pipeline (Oxford-IIIT Pets):** Verified download & safe extraction, image inspection & quarantine, deterministic 65/15/20 stratified splitting with locked official `test` set, validation, and local DVC pipeline (`mship data ...`).
- **Milestone 3 (Training Pipeline):** Manifest-backed `PetsManifestDataset`, ResNet18 training loop, Safetensors checkpoints, and MLflow 3 SQLite tracking (`mship train ...`).
- **Milestone 4 (Custom PyTorch Experimentation):** Modular custom CNNs (`custom_cnn`, `deeper_cnn`, `bn_dropout_cnn`, `residual_cnn`, `resnet18`), optimizers/schedulers/augmentations, classification evaluation metrics, multi-run comparison, and CLI (`mship experiment ...`, `mship model summary`).
- **Milestone 5 (Candidate Packaging & Quality Gates):** General-purpose candidate packaging, independent structured verification (`verification_report.json`), preprocessing consistency checks, independent `gate` dataset evaluation, configurable thresholds (`PASS`/`FAIL`/`INCOMPLETE`), Python SDK (`modelship`), and CLI (`mship candidate create|verify|evaluate|report|validate`).
- **Milestone 6 (Release Engineering, Signed Receipts & Authorization):** Canonical float-free `ReleaseReceipt`, independent verification (`VALID`/`INVALID`/`INCOMPLETE`), Ed25519 detached signatures & separated `TrustPolicy`, GitHub Artifact Attestations (`gh attestation verify`), locked release state machine (`CREATED` → `VERIFIED` → `ACTIVE`/`SUPERSEDED`/`REVOKED`), `PromotionAuthorization` (honest solo mode + team separation-of-duties hook), `RollbackAuthorization`, and CLI (`mship release ...`).
- **Milestone 7 (ONNX Export, Deployment Packages, FastAPI Serving & Deployment Records):** Framework-agnostic `ModelExporter` + PyTorch-to-ONNX export & parity validation (`mship export ...`), PyTorch-free verifiable `DeploymentPackage`, PIL/NumPy & tensor preprocessors, `ONNXRuntimeInferenceRuntime`, FastAPI inference API (`/health/live`, `/health/ready`, `/v1/model`, `/v1/predict`), PostgreSQL + SQLAlchemy 2.x + Alembic deployment/prediction records (`serve_unrecorded` & `fail_closed`), PyTorch-free multi-stage Docker & Compose stack, and `mship deploy ...` CLI/SDK.
- **Milestone 8 (Monitoring, Observability, Drift Detection & Model Performance):** Thread-safe bounded `MetricsRegistry` & Prometheus `/metrics` endpoint, extensible model-agnostic input/output/evaluation adapters, Alembic `0002_monitoring_tables` persistence (`monitoring_snapshots`, `drift_evaluations`, `ground_truth_labels`, `performance_evaluations`, `monitoring_alerts`, `prediction_outcomes`), PSI/KS/Chi-square input & prediction drift detection, duplicate-protected delayed ground-truth labeling & evaluation, deduplicated alerting (no automatic rollback), `mship monitor ...` CLI/SDK, and optional Prometheus + Grafana Compose stack.

## Documentation

- [Architecture Overview](docs/architecture.md)
- [Data Pipeline Guide](docs/data_pipeline.md)
- [Training Pipeline Guide](docs/training_pipeline.md)
- [Experimentation Framework](docs/experiments.md)
- [Candidates & Quality Gates](docs/candidates_and_gates.md)
- [Release Engineering & Signed Receipts](docs/release_engineering.md)
- [Model Deployment, ONNX Export & FastAPI Serving](docs/deployment_and_serving.md)
- [Monitoring, Observability & Drift Detection](docs/monitoring_and_observability.md)

## Quickstart (Windows PowerShell)

```powershell
uv venv --python 3.12
.\.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"

mship --help
mship doctor
mship data status
mship model summary --arch residual_cnn
```
