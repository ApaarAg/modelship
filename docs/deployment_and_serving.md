# ModelShip Model Deployment, ONNX Export & FastAPI Serving (Milestone 7)

## 1. Deployment Architecture

Milestone 7 bridges verified ModelShip releases to isolated inference serving without coupling serving runtime containers to PyTorch, torchvision, MLflow, or datasets:

```text
Verified Release (receipt.json + optional signature) + PromotionAuthorization
  └──▶ Stage 1: ONNXExporter (PyTorch Safetensors ──▶ ONNX + ORT parity validation)
        └──▶ Stage 2: DeploymentPackage (verifiable, PyTorch-free bundle)
              └──▶ Stages 3-5: FastAPI + ONNXRuntime CPU ──▶ PostgreSQL (Deployments + Predictions)
```

Architectural boundaries stay strictly separated:
- **Release receipt (`receipt.json`):** What model, metrics, and evidence passed quality gates.
- **Promotion receipt (`promotion_receipt.json`):** Who authorized the release for `environment`.
- **Deployment record (`deployments` table):** Operational deployment attempts (`PENDING`, `DEPLOYING`, `ACTIVE`, `FAILED`, `SUPERSEDED`).
- **Prediction record (`predictions` table):** Latency/batch/status telemetry per request (zero raw tensor persistence by default).

---

## 2. Export Architecture (`src/modelship/deploy/exporter.py`)

`ModelExporter` defines a framework-extensible protocol producing durable `ExportRecord` manifests under `.modelship/artifacts/exports/<export_id>/`:
- Supports built-in ModelShip architectures (`resnet18`, `custom_cnn`, `deeper_cnn`, `bn_dropout_cnn`, `residual_cnn`) reconstructed cleanly from `CandidateRecord.training_config`, `ModelIOSpec`, and Safetensors weights (`strict=True`).
- Supports arbitrary user `nn.Module` models via explicit Python `model=` or `model_adapter=` callbacks—**never** via unsafe pickle deserialization or executing code paths from JSON manifests.
- Rejects unverified (`CREATED`) or `REVOKED` releases fail-closed.

---

## 3. ONNX Export & Numerical Parity

`ONNXExporter` uses PyTorch's supported `torch.onnx.export(..., dynamo=True, external_data=False, opset_version=18, dynamic_shapes=...)` so all model weights serialize deterministically into a single `model.onnx` artifact.

After export, `_validate_onnx_artifact` checks:
1. File SHA-256 and exact byte size against `ExportRecord`.
2. `onnx.checker.check_model` structural integrity.
3. `onnxruntime.InferenceSession(..., providers=["CPUExecutionProvider"])` initialization.
4. Input/output tensor names, ranks, shapes (including dynamic batch dimensions `batch=1, 3`), and element dtypes matching `ModelIOSpec`.
5. CPU numerical parity against the source PyTorch model using configurable tolerances (`atol=1e-4`, `rtol=1e-4`), recording `max_abs_error` and `max_rel_error`.

Exports failing any validation or tolerance check are cleaned up and rejected with `ExportError`.

---

## 4. Deployment Package Format (`src/modelship/deploy/package.py`)

A deployment package contains only verified inference files (never checkpoints, private keys, MLflow DBs, or datasets):

```text
<package_id>/
├── manifest.json            # Immutable DeploymentManifest binding all digests & configs
├── manifest.sha256          # SHA-256 checksum of manifest.json
├── model.onnx               # Verified ONNX artifact
├── preprocess.json          # Canonical PreprocessSpec matching ReleaseReceipt
├── release_receipt.json     # Immutable ReleaseReceipt
├── promotion_receipt.json   # Approved PromotionAuthorization for target environment
├── export_receipt.json      # Validated ExportRecord
└── signature.json           # Optional detached Ed25519 SignatureEnvelope
```

`verify_deployment_package()` blocks path traversal, symlinks, unexpected files (e.g. `*.private.pem` or `*.safetensors`), missing/tampered files, environment mismatch, unapproved promotions, and invalid or untrusted signatures (`TrustPolicy`). It executes without importing `torch` or `mlflow`.

---

## 5. Preprocessing Adapters (`src/modelship/serve/preprocess.py`)

- **`TensorPreprocessor`:** Validates numeric multi-dimensional arrays/lists for generic single- and multi-input ONNX models (`identity` steps), checking exact rank, static/dynamic dimensions, dtype compatibility, and finiteness (`NaN`/`Inf` rejected).
- **`ImageClassificationPreprocessor`:** Uses `PIL` + `numpy` only (zero `torch`/`torchvision` dependency) to replicate `exif_and_rgb`, `resize(shorter_side=256)`, `center_crop(224x224)`, and `IMAGENET1K_V1` normalization for `images_base64` payloads, or validates already-tensorized NCHW `image` arrays.
- Any unknown preprocessing step `kind` or unsupported parameter raises `DeploymentPackageError` immediately—never falling back silently to defaults.

---

## 6. ONNX Runtime Inference Backend (`src/modelship/serve/runtime.py`)

`ONNXRuntimeInferenceRuntime` implements the framework-independent `InferenceRuntime` protocol (`load`, `predict`, `health`, `close`) with thread-safe instance isolation (no global mutable model state), `SessionOptions` thread configuration from `ServingPackageConfig`, batch consistency checks across multi-input models, and output finiteness checks.

---

## 7. FastAPI Serving Endpoints (`src/modelship/serve/app.py`)

| Endpoint | Purpose | Failure Behavior |
| --- | --- | --- |
| `GET /health/live` | Process liveness (DB-independent) | Always HTTP `200` while app runs |
| `GET /health/ready` | Package verified + ORT loaded (+ DB if `require_database_ready=true`) | HTTP `503` until ready |
| `GET /v1/model` | Safe contract metadata (name, version, release/export IDs, I/O specs) | HTTP `503` if runtime not ready |
| `POST /v1/predict` | Validated batch tensor/image inference + optional DB telemetry | HTTP `413` oversized, `422` invalid shape/NaN/batch, `503` fail-closed DB/runtime unavailable |

Startup loads and verifies the package once inside FastAPI's `lifespan` manager. Raw stack traces and full tensor payloads are never returned or logged by default. ASGI middleware enforces `min(MODELSHIP_SERVE_MAX_REQUEST_BYTES, package.serving_config.max_request_bytes)` per request and assigns `X-Request-ID`. Image preprocessing keeps Pillow decompression-bomb protection active (`DecompressionBombError`/`DecompressionBombWarning` -> HTTP `422`), checks decoded pixel dimensions against `MODELSHIP_SERVE_MAX_IMAGE_PIXELS` (`25_000_000` default) before pixel conversion, and caps cumulative pixels per batch to prevent decompression-bomb DoS.

---

## 8. PostgreSQL Schema, Migrations & Persistence Modes

Tables managed explicitly via Alembic (`alembic.ini`, `migrations/versions/0001_deployments_and_predictions.py`, and partial unique index `uq_deployments_env_active` in `0004_control_plane_sod_and_active_deployment.py`):

- **`deployments`**: PK `deployment_id`, indexed `release_id`, `promotion_id`, `environment`, `status` (`CHECK` in `PENDING | DEPLOYING | ACTIVE | FAILED | SUPERSEDED`), `previous_deployment_id` (self-FK), `package_digest_sha256`, `runtime_backend`, `runtime_version`, timestamps, `failure_reason`, `deployment_metadata` (`JSONB`). PostgreSQL is authoritative for Control Plane-managed active deployment state; partial unique index `uq_deployments_env_active` guarantees at most one `ACTIVE` deployment per environment while prior `ACTIVE` rows transition to `SUPERSEDED` inside the same transaction (legacy `environments/<env>.json` files are reconciled from DB state).
- **`predictions`**: PK `prediction_id`, FK `deployment_id -> deployments.deployment_id` (`ON DELETE RESTRICT`), `release_id`, `model_version`, `request_id`, timestamps, `latency_ms >= 0`, `status` (`SUCCESS | ERROR`), `batch_size >= 1`, `error_category`. Raw inputs/outputs are omitted.

**Database Failure Modes (`MODELSHIP_SERVE_PERSISTENCE_MODE`):**
- **`serve_unrecorded` (default):** Prediction responses always wait for `session.commit()` before setting `recorded: true`. If PostgreSQL/DB commit fails, inference still returns the prediction with `recorded: false` and `prediction_id: null`, logging the error type safely without sensitive payloads.
- **`fail_closed`:** Any prediction persistence failure aborts the response cleanly with HTTP `503` (`persistence_unavailable`).

---

## 9. Docker & Compose Serving Setup

- **[`Dockerfile`](../backend/Dockerfile):** Multi-stage `python:3.12-slim` image installing [`requirements-serve.txt`](../backend/requirements-serve.txt) and `pip install --no-deps .` (so PyTorch, torchvision, MLflow, and DVC never enter the runtime image), running as non-root `USER modelship`, exposing port `8000`, and running `HEALTHCHECK`.
- **[`docker-compose.yml`](../docker-compose.yml):** Defines `postgres` (`postgres:16-alpine` with named volume `modelship_pgdata` and `pg_isready` healthcheck) and `api` (mounting a verified deployment package read-only at `/app/package:ro`).
- **[`.env.serve.example`](../backend/.env.serve.example):** Documents serving runtime and local PostgreSQL development environment variables without real secrets.

### Key `MODELSHIP_SERVE_*` Environment Variables

- `MODELSHIP_SERVE_PACKAGE_DIR`: Path to verified deployment package directory.
- `MODELSHIP_SERVE_ENVIRONMENT`: Deployment environment (`staging`, `production`, etc.).
- `MODELSHIP_SERVE_DATABASE_URL`: PostgreSQL SQLAlchemy URL (`postgresql+psycopg://user:pw@host:5432/db`).
- `MODELSHIP_SERVE_PERSISTENCE_MODE`: `serve_unrecorded` (default) or `fail_closed`.
- `MODELSHIP_SERVE_REQUIRE_DATABASE_READY`: Whether `/health/ready` requires DB connectivity (`false` default).
- `MODELSHIP_SERVE_MAX_REQUEST_BYTES` / `MODELSHIP_SERVE_MAX_BATCH_SIZE` / `MODELSHIP_SERVE_MAX_IMAGE_PIXELS`: Payload and image limits (`5242880` bytes default ceiling bounded by `package.serving_config.max_request_bytes`, `32` samples, `25000000` max image pixels).
- **Local Subprocess Logs & Scoped Compose Lifecycle**: `local-uvicorn` redirects child `stdout`/`stderr` to `<work_dir>/logs/<deployment_id>.log` (preventing unread pipe deadlocks on sustained logging). `docker-compose` deployment failure cleanup and `stop_local_deployment` scope strictly to the deployment's `api` service/container (`docker compose stop api` / `rm -f api`), leaving PostgreSQL, Prometheus, Grafana, and unrelated services running.
- `MODELSHIP_SERVE_REQUIRE_SIGNATURE` / `MODELSHIP_SERVE_TRUST_POLICY_PATH` / `MODELSHIP_SERVE_KEYS_DIR`: Optional Ed25519 verification policy for packages.

```powershell
# Apply migrations and start PostgreSQL + Serving API via Docker Compose (when Docker daemon is running)
docker compose up -d postgres
docker compose run --rm api alembic upgrade head
docker compose up -d api
```

---

## 10. Verified End-to-End Local Workflow Demonstration

Executed on this workstation against the real Milestone 5 Oxford-IIIT Pets ResNet18 candidate (`.modelship/artifacts/candidates/pets-smoke-rc1`) with `mship` CLI + `local-uvicorn` + Alembic migrations (Docker Compose manifest validated with `docker compose config --quiet` exit `0`; Docker Desktop Linux Engine daemon was stopped on this host so container `docker build` / `compose up` was not run live):

```powershell
mship release keys generate demo-m7-key --keys-dir $keysDir --trust-policy $trustFile --trust
mship release create .modelship/artifacts/candidates/pets-smoke-rc1 --version 1.0.0 --release-id rel-pets-m7 --output-dir $relDir
mship release sign rel-pets-m7 --key-id demo-m7-key --keys-dir $keysDir --output-dir $relDir
mship release verify rel-pets-m7 --output-dir $relDir --keys-dir $keysDir --trust-policy $trustFile --require-signature
mship release promote rel-pets-m7 --environment staging --reason "Milestone 7 ResNet18 ONNX deploy" --confirm --output-dir $relDir --keys-dir $keysDir --trust-policy $trustFile --require-signature

mship export create rel-pets-m7 --export-id exp-pets-m7 --output-dir $expDir --releases-dir $relDir --keys-dir $keysDir --trust-policy $trustFile --require-signature
mship export verify exp-pets-m7 --output-dir $expDir --releases-dir $relDir

mship deploy package rel-pets-m7 --environment staging --package-id pkg-pets-m7 --output-dir $pkgDir --releases-dir $relDir --exports-dir $expDir --keys-dir $keysDir --trust-policy $trustFile --require-signature
mship deploy verify "$pkgDir/pkg-pets-m7" --keys-dir $keysDir --trust-policy $trustFile --require-signature

mship deploy migrate --database-url $dbUrl
mship deploy start "$pkgDir/pkg-pets-m7" --environment staging --mode local-uvicorn --database-url $dbUrl --host 127.0.0.1 --port 8177 --keys-dir $keysDir --trust-policy $trustFile --require-signature --deployment-id dep-pets-m7
mship deploy active --environment staging --database-url $dbUrl
mship deploy records dep-pets-m7 --database-url $dbUrl
mship deploy stop dep-pets-m7
```

Observed results:
- `ONNXExporter`: exported `exp-pets-m7` (`opset=18`, `max_abs=3.13e-07`, `max_rel=8.02e-05`), all 5 validation checks `VALID`.
- `GET /health/live` -> `200`, `GET /health/ready` -> `200` (`ready: true`, `package_verified: true`, `database_healthy: true`), `GET /v1/model` -> `200` (`oxford-pets-resnet18`, `onnxruntime-cpu`, `37` class labels).
- `POST /v1/predict` with JPEG `images_base64` -> `200` (`recorded: true`, `prediction_id: pred_c381d94fc2d94b9a`, `logits_len=37`, `latency_ms=111.4028`).
- `POST /v1/predict` with malformed shape -> `422` (`invalid_input`, safe error message, `ERROR` telemetry recorded cleanly).

---

## 11. Security Assumptions & Known Limitations

- **Supported model export types:** Built-in `SUPPORTED_ARCHITECTURES` reconstruct safely without pickle; arbitrary user `nn.Module` architectures require an explicit Python `model` or `model_adapter` callback (unsupported in purely declarative CLI without custom code registration) and must trace cleanly via `torch.onnx.export`.
- **Single-file ONNX limit (`external_data=False`):** Weights must fit within Protobuf's single-file limit (< 2 GB); very large multi-gigabyte LLMs would require external data sharding support in a future milestone.
- **CPU serving & solo local DB:** Serving targets CPU ONNX Runtime inference cleanly (`ServingPackageConfig`). Production metrics (`/metrics`), statistical drift detection, delayed ground-truth labeling, deduplicated alerts, and optional Prometheus/Grafana dashboards are documented in [Monitoring & Observability](monitoring_and_observability.md); canary rollouts and automated rollback execution belong to later milestones.
