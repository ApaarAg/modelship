# ModelShip Monitoring, Observability, Drift & Performance (Milestone 8)

## 1. Architecture Overview

Milestone 8 adds framework-independent observability, statistical drift detection, delayed ground-truth performance evaluation, and deduplicated alerting on top of Milestone 7 serving without importing PyTorch into serving containers and without mutating immutable historical release receipts or performing unapproved automatic rollbacks.

```text
FastAPI Inference API (src/modelship/serve/app.py + service.py)
 ├──▶ In-Memory Bounded MetricsRegistry ──▶ GET /metrics (Prometheus) & GET /v1/monitoring/status
 ├──▶ Bounded StreamingTelemetryAccumulator (O(1) stats, zero raw inputs/images persisted)
 └──▶ SQLAlchemyPersistenceAdapter (predictions + compact prediction_outcomes)
        │
        ├──▶ Alembic 0002 Monitoring Tables (PostgreSQL / SQLite)
        │     ├── prediction_outcomes       # Discrete/scalar predicted outcomes only
        │     ├── monitoring_snapshots      # Bounded metrics + feature/output summaries
        │     ├── drift_evaluations         # Input & prediction drift verdicts
        │     ├── ground_truth_labels       # Delayed labels (UNIQUE prediction_id + sample_index)
        │     ├── performance_evaluations   # Classification / multilabel / regression metrics
        │     └── monitoring_alerts         # Deduplicated OPEN/RESOLVED operational alerts
        │
        ├──▶ mship monitor ... CLI & Python SDK (modelship.*)
        └──▶ Optional Docker Compose 'monitoring' profile (Prometheus ──▶ Grafana)
```

---

## 2. Production Metrics & Security Controls

`MetricsRegistry` (`src/modelship/monitor/metrics.py`) is thread-safe (`threading.Lock`), bounded in memory via `deque(maxlen=metrics_window_size)` (default `1024`), and strictly isolates metrics per `deployment_id`.

### Exported Prometheus Metric Families (`GET /metrics`)

- `modelship_deployment_info`: Active deployment identity metadata (`1`)
- `modelship_deployment_available`: Readiness state (`1` ready, `0` not ready)
- `modelship_predictions_total{..., status="success|error"}`: Request outcomes counter
- `modelship_prediction_items_total{..., status="success|error"}`: Total processed items counter
- `modelship_prediction_throughput_rps`: Recent inference throughput (requests/sec)
- `modelship_prediction_error_rate`: Ratio of failed predictions to total requests
- `modelship_prediction_latency_seconds` (`_bucket`, `_sum`, `_count`): Latency histogram
- `modelship_prediction_latency_p50_ms`, `p95_ms`, `p99_ms`: Sliding-window percentile gauges
- `modelship_http_errors_total{..., method, path_template, status_code}`: HTTP 4xx/5xx counter
- `modelship_prediction_persistence_failures_total{..., mode}`: Prediction DB write failures counter
- `modelship_drift_score{..., scope="INPUT|PREDICTION"}`: Latest synced DB `max_psi` gauge
- `modelship_performance_metric{..., metric}`: Latest synced DB delayed evaluation metrics
- `modelship_active_alerts{..., severity="WARNING|CRITICAL"}`: Open alert counts by severity

### Security & Cardinality Guarantees

- **Zero raw inputs/outputs or PII** are stored in metrics or logs.
- **No unbounded labels:** `request_id`, `prediction_id`, and arbitrary URL paths are never exported; unknown HTTP paths collapse to `path_template="/_unmatched"`.
- **Optional Endpoint Protection:** Set `MODELSHIP_SERVE_MONITORING_AUTH_TOKEN` to require `Authorization: Bearer <token>` or `X-ModelShip-Monitoring-Token` (verified via constant-time `secrets.compare_digest`) on `/metrics` and `/v1/monitoring/status`. Set `MODELSHIP_SERVE_ENABLE_METRICS=false` to disable both routes (`404`).

---

## 3. PostgreSQL Schema & Migrations

Monitoring tables are added incrementally in `migrations/versions/0002_monitoring_tables.py` (`down_revision = "0001_deployments_and_predictions"`):

- Apply migrations: `mship deploy migrate --database-url <sqlalchemy-url>` (or `alembic upgrade head`).
- `prediction_outcomes` stores only compact predicted classes/confidences or scalar regression targets keyed by `(prediction_id, sample_index)` inside the same transaction as `predictions`. Raw tensors/images are never written.
- `ground_truth_labels` enforces `UNIQUE (prediction_id, sample_index)` at the database constraint level.
- `monitoring_alerts` enforces a partial unique index `uq_monitoring_alerts_open_dedupe` on `(deployment_id, dedupe_key) WHERE status = 'OPEN'`.

---

## 4. Extensible Adapters (`src/modelship/monitor/adapters.py`)

Monitoring does not assume Oxford-IIIT Pets, ResNet18, or 37 classes:

- **Input Adapters (`InputSummaryAdapter`):**
  - `ImageStatsInputAdapter`: Summarizes `[N, C, H, W]` batches for any channel count/resolution via derived channel pixel mean/std distributions + spatial shapes (`raw_images_stored=False`).
  - `TabularNumericInputAdapter`: Summarizes 1D/2D numeric arrays and capped categorical features (`max_categories=64`, tail rolled into `__other__`).
  - `AutoInputSummaryAdapter`: Dispatches dynamically from tensor rank and `ModelIOSpec`.
- **Output Adapters (`OutputSummaryAdapter`):**
  - `ClassificationOutputAdapter`: Binary and N-class multiclass logits or probabilities.
  - `MultilabelOutputAdapter`: Independent multi-label sigmoid probabilities and per-label positive rates.
  - `RegressionOutputAdapter`: Continuous single/multi-target predictions without probability assumptions.
  - `GenericTensorOutputAdapter`: Fallback L2-norm summaries for custom tensor outputs.
- **Evaluation Adapters (`PerformanceEvaluationAdapter`):** Register custom task evaluators on `MonitoringAdapterRegistry.register_evaluation_adapter(...)`.

---

## 5. Drift Detection Methodology & Assumptions

Implemented in pure NumPy and Python stdlib (`src/modelship/monitor/drift.py`, PyTorch-free & SciPy-free for minimal serving containers):

1. **Population Stability Index (PSI):** Bins continuous values onto reference quantile edges (clamping outer tails smoothly so distribution shifts outside training bounds register in tail bins) with `eps=1e-6` smoothing. Default thresholds: `warning >= 0.10`, `critical >= 0.25`. Constant reference distributions explicitly split on out-of-range scalar shifts.
2. **Two-Sample Kolmogorov–Smirnov (KS):** Computes two-sample supremum `D = sup |F_ref(x) - F_cur(x)|` with Stephens asymptotic p-value. When evaluating persisted privacy-safe `NumericFeatureSummary` histograms without raw samples, `D` is computed over aligned empirical bin CDFs (flagged in `warnings`).
3. **Pearson Chi-Square Test:** Symmetric `2 x K` contingency comparison `[reference_counts, current_counts]` with exact upper incomplete gamma `Q(df/2, chi2/2)` p-values. Flags Cochran's low expected-cell condition (`< 5` across `> 20%` of cells or min expected `< 1`) with `assumptions_met=False`.
4. **Never Silently Passes Invalid Inputs:** Empty batches, zero valid finite observations, missing expected features, or `non_finite_rate > max_non_finite_rate_critical` yield `INVALID`. Samples below `min_samples` (default `30`) yield `INSUFFICIENT_DATA`. Excessive missingness flags `WARNING`/`CRITICAL`.

---

## 6. Delayed Ground-Truth Evaluation Workflow

1. **Predict:** `POST /v1/predict` returns `prediction_id` and commits compact `prediction_outcomes`.
2. **Attach Labels Later:** Ingest delayed labels via CLI (`mship monitor labels add`) or SDK (`ingest_ground_truth_labels`). Task compatibility, class names, `sample_index < batch_size`, numeric finiteness, and duplicate rejection (`UNIQUE(prediction_id, sample_index)`) are strictly enforced.
3. **Evaluate:** Aggregate joined pairs (`mship monitor evaluate <deployment-id>`) respecting `min_samples`:
   - **Classification:** `accuracy`, `macro_precision`, `macro_recall`, `macro_f1`, `weighted_*`.
   - **Multilabel:** `exact_match_accuracy`, `hamming_accuracy`, `micro_*`, `macro_f1`.
   - **Regression:** `mae`, `mse`, `rmse`, `r2` (`None` + `r2_computable=False` when `n < 2` or zero ground-truth variance `SS_tot == 0`).
4. Historical `receipt.json` files remain strictly immutable.

---

## 7. Alerting Engine & Rules

`AlertThresholdConfig` configures warning and critical limits across:

- `DEPLOYMENT_UNAVAILABLE` (readiness false)
- `HIGH_LATENCY` (`latency_p95_ms`, `latency_p99_ms`)
- `HIGH_ERROR_RATE` (guarded by `min_error_rate_samples`)
- `PERSISTENCE_FAILURE` (DB write failure count)
- `INPUT_DRIFT` / `PREDICTION_DRIFT` (`WARNING`, `CRITICAL`, `INVALID`; `INSUFFICIENT_DATA` never auto-resolves prior drift)
- `PERFORMANCE_DEGRADATION` (classification `accuracy`/`macro_f1` floors; regression `mae`/`rmse` ceilings)

Alerts deduplicate cleanly on `(deployment_id, dedupe_key)` (`occurrence_count` increments on repeated cycles), auto-resolve when metrics recover, or resolve manually via CLI/SDK. **ModelShip Milestone 8 never executes automatic rollbacks**; operators decide when to invoke `mship release rollback authorize`.

---

## 8. CLI Reference (`mship monitor`)

```powershell
# 1. Check live endpoint readiness & open alert count
mship monitor status --url http://127.0.0.1:8000 --database-url $dbUrl

# 2. Fetch live JSON metrics or raw Prometheus exposition
mship monitor metrics --url http://127.0.0.1:8000 --json
mship monitor metrics --url http://127.0.0.1:8000 --raw
mship monitor metrics --deployment-id dep-staging-01 --database-url $dbUrl

# 3. Evaluate input & prediction drift against a saved ReferenceProfile
mship monitor drift --reference .\ref_profile.json --url http://127.0.0.1:8000 --deployment-id dep-staging-01 --persist --json

# 4. Ingest delayed ground-truth labels (single CLI entry or batch JSON/JSONL file)
mship monitor labels add --prediction-id pred_0123abcd --label Abyssinian --database-url $dbUrl
mship monitor labels add --file .\delayed_labels.json --skip-duplicates --database-url $dbUrl

# 5. Evaluate delayed performance & list/resolve alerts
mship monitor evaluate dep-staging-01 --min-samples 20 --database-url $dbUrl --json
mship monitor alerts --deployment-id dep-staging-01 --evaluate --database-url $dbUrl
mship monitor alerts --resolve alt_89abcdef0123 --note "Verified upstream fix" --database-url $dbUrl

# 6. Full monitoring report (metrics + drift + delayed evaluation + alerts)
mship monitor report --url http://127.0.0.1:8000 --deployment-id dep-staging-01 --reference .\ref_profile.json --evaluate --database-url $dbUrl --output .\monitoring_report.json
```

---

## 9. Python SDK Examples

```python
import numpy as np
import modelship
from modelship.contracts import FeatureSpec, ModelIOSpec, ModelMetadata

# Build a privacy-safe reference profile for a generic regression model
meta = ModelMetadata(
    name="demand-regressor",
    model_version="1.0.0",
    framework="onnx",
    task="regression",
    io_spec=ModelIOSpec(
        inputs=[FeatureSpec(name="features", dtype="float32", shape=[-1, 4])],
        outputs=[FeatureSpec(name="target", dtype="float32", shape=[-1, 1])],
    ),
)
rng = np.random.default_rng(42)
ref = modelship.build_reference_profile(
    reference_id="ref-demand-v1",
    model_metadata=meta,
    release_id="rel-demand-1.0.0",
    inputs={"features": rng.normal(0.0, 1.0, size=(200, 4))},
    outputs={"target": rng.normal(50.0, 5.0, size=(200, 1))},
)
modelship.save_reference_profile(ref, ".modelship/monitors/ref-demand-v1.json")

# Evaluate drift & delayed labels on an active deployment
in_drift = modelship.evaluate_input_drift(ref, {"features": rng.normal(2.5, 1.0, size=(100, 4))})
print(in_drift.status, in_drift.max_psi)

report = modelship.create_monitoring_report(
    deployment_id="dep-staging-01",
    service_url="http://127.0.0.1:8000",
    reference_profile=ref,
    evaluate_performance=True,
    min_eval_samples=20,
    database_url="sqlite+pysqlite:///.modelship/deploy_records.db",
)
print(report.overall_health, len(report.open_alerts))
```

---

## 10. Optional Prometheus & Grafana Stack

Prometheus and Grafana are **optional** (`profiles: ["monitoring"]` in `docker-compose.yml`) and are not required for core inference or CLI monitoring:

```powershell
# Start core API + PostgreSQL only:
docker compose up -d postgres api

# Or start API + PostgreSQL + Prometheus (port 9090) + Grafana (port 3000):
docker compose --profile monitoring up -d
```

- Prometheus config: [monitoring/prometheus/prometheus.yml](../backend/monitoring/prometheus/prometheus.yml) scrapes `http://api:8000/metrics` every `15s`.
- Grafana provisioning: [monitoring/grafana/provisioning/datasources/datasource.yml](../backend/monitoring/grafana/provisioning/datasources/datasource.yml) + [monitoring/grafana/provisioning/dashboards/dashboards.yml](../backend/monitoring/grafana/provisioning/dashboards/dashboards.yml) automatically mount [monitoring/grafana/dashboards/modelship_overview.json](../backend/monitoring/grafana/dashboards/modelship_overview.json) displaying Deployment Health, Request Throughput, Latency Percentiles (`p50`/`p95`/`p99`), Prediction & HTTP Error Rates, Drift Status, Model Performance & Persistence Failures, and Active Open Alerts.
