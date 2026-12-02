# ModelShip Candidate Packaging, Verification & Quality Gates (Milestone 5)

## 1. Candidate Lifecycle

ModelShip separates model training from release qualification:

`Training Run → Candidate Package → Independent Verification → Gate Evaluation → Quality Decision (PASS | FAIL | INCOMPLETE)`

---

## 2. Candidate Directory Structure

```text
<candidate_id>/
├── manifest.json                 # Canonical JSON CandidateManifest (Milestone 2 contract)
├── candidate.json                # CandidateRecord (run ID, framework/software versions, digests)
├── artifacts/
│   ├── best.safetensors          # Model weights (Safetensors)
│   ├── model_metadata.json       # Canonical JSON ModelMetadata
│   ├── preprocess_spec.json      # Canonical JSON PreprocessSpec
│   ├── class_to_idx.json         # Deterministic label mapping (when applicable)
│   └── training_config.json      # Validated TrainingConfig
├── verification_report.json      # Structured VerificationReport
├── gate_report.json              # GateReport (metrics, thresholds, check results, decision)
└── quality_decision.json         # Machine-readable QualityDecision
```

ModelShip never copies training datasets into candidate directories and never overwrites an existing `<candidate_id>` directory.

---

## 3. Manifest & Report Schemas

- **`manifest.json` (`CandidateManifest`):** Immutable, canonical-JSON-compliant Milestone 2 contract binding `model`, `dataset`, `preprocess`, `checkpoint`, and `extra_artifacts`.
- **`candidate.json` (`CandidateRecord`):** Records `candidate_id`, `created_at`, `software_version`, `architecture`, `framework`, `framework_version`, `run_id`, `checkpoint_sha256`, `dataset_manifest_digests`, `class_to_idx`, and `manifest_sha256`.
- **`verification_report.json` & `gate_report.json`:** Neither file embeds its own digest inside itself; compute external hashes via `mship hash file` if needed.

---

## 4. Artifact Verification

`verify_candidate` runs without executing any model code and emits structured `VerificationCheck` entries for:
- Candidate directory and `manifest.json` schema validity
- `candidate.json` consistency with `manifest.json`
- Presence, byte size, SHA-256 checksum, and path-traversal safety for `checkpoint` and all `extra_artifacts`
- Directory hygiene (`no_unexpected_files` in `artifacts/` and root)
- `PreprocessSpec` and `ModelMetadata` canonical JSON consistency

---

## 5. Quality-Gate Configuration

Configure thresholds in YAML/JSON (`--gate-config`) or CLI flags (`QualityGateConfig`):

```yaml
min_accuracy: 0.70
min_macro_f1: 0.65
min_recall: 0.65
max_model_size_mb: 100.0
```

- Unspecified thresholds stay `None` and are reported as `NOT_CONFIGURED` rather than inventing default guarantees.
- `max_latency_ms` is evaluated only when `--measure-latency` (or `measure_latency=True`) runs the explicit single-sample inference benchmark; otherwise, configuring `max_latency_ms` without measuring it yields `INCOMPLETE`.
- **Decision semantics:**
  - `PASS`: Integrity verified, evaluation completed, at least one threshold configured, and all configured checks passed.
  - `FAIL`: Artifact verification failed or at least one mandatory check failed.
  - `INCOMPLETE`: Evaluation errored, required evidence/metric is missing, or zero thresholds were configured.

---

## 6. Metric Definitions & Task Extensibility

`ClassificationTaskEvaluator` (implementing the `TaskEvaluator` protocol) computes:
- `accuracy`, `macro_precision`, `macro_recall`, `macro_f1`
- `weighted_precision`, `weighted_recall`, `weighted_f1`
- `per_class` (`precision`, `recall`, `f1`, `support`), `confusion_matrix`, `classification_report`
- `model_size_mb` (checkpoint size in MiB) and optional `latency_ms`

Custom tasks can plug in a custom `TaskEvaluator` implementation and `custom_min_thresholds` / `custom_max_thresholds`.

---

## 7. Dataset Split Isolation & Gate Methodology

- **`train` (`2,393`):** Model optimization only.
- **`val` (`551`):** Experiment comparison, early stopping, and hyperparameter tuning.
- **`gate` (`736`):** Independent candidate quality evaluation (`mship candidate evaluate`).
- **`test` (`3,669`):** Locked final evaluation only — explicitly rejected by `evaluate_candidate_gate`.

> **Adaptive overfitting note:** Although `gate` is separate from `train` and `val`, repeatedly iterating on the same `gate` set during model development can cause adaptive overfitting. Treat `gate` as an independent release check rather than an optimization signal.

Gate evaluation enforces preprocessing consistency between `manifest.preprocess` and evaluation transforms before running inference.

---

## 8. CLI Examples (Oxford-IIIT Pets End-to-End)

```powershell
.\.venv\Scripts\Activate.ps1

# 1. Create a candidate from a completed training run
mship candidate create --run-dir .\.modelship\artifacts\runs\smoke-real --candidate-id pets-resnet18-rc1 --version 1.0.0

# 2. Verify artifact integrity
mship candidate verify .\.modelship\artifacts\candidates\pets-resnet18-rc1

# 3. Evaluate against the independent gate dataset (never touches val or test)
mship candidate evaluate .\.modelship\artifacts\candidates\pets-resnet18-rc1 --min-accuracy 0.70 --min-macro-f1 0.65 --max-size-mb 100.0 --device auto

# 4. Inspect durable reports
mship candidate report .\.modelship\artifacts\candidates\pets-resnet18-rc1
```

---

## 9. Python SDK Examples

### Oxford-IIIT Pets Candidate SDK Flow

```python
from modelship import (
    QualityGateConfig,
    create_candidate_from_run,
    evaluate_candidate,
    read_candidate_reports,
    verify_candidate,
)

cand_dir = create_candidate_from_run(
    ".modelship/artifacts/runs/smoke-real", candidate_id="pets-rc1"
)
ver = verify_candidate(cand_dir)
assert ver.passed

gate_report, decision = evaluate_candidate(
    cand_dir,
    gate_config=QualityGateConfig(min_accuracy=0.70, min_macro_f1=0.65),
)
print(decision.decision, gate_report.metrics["accuracy"])
```

### Custom PyTorch `nn.Module` Packaging & Gate Evaluation

```python
import torch
from modelship import (
    QualityGateConfig,
    create_candidate,
    evaluate_candidate,
)
from modelship.contracts import (
    ArtifactMetadata,
    DatasetMetadata,
    FeatureSpec,
    ModelIOSpec,
    ModelMetadata,
    PreprocessSpec,
    PreprocessStep,
)


class MyGrayscaleNet(torch.nn.Module): ...


mm = ModelMetadata(
    name="my-grayscale-net",
    model_version="1.0.0",
    framework="pytorch",
    task="classification",
    io_spec=ModelIOSpec(
        inputs=[FeatureSpec(name="image", dtype="float32", shape=[-1, 1, 32, 32])],
        outputs=[FeatureSpec(name="logits", dtype="float32", shape=[-1, 4])],
    ),
)
pp = PreprocessSpec(
    pipeline_name="grayscale-32x32",
    steps=[PreprocessStep(name="norm", kind="normalize", params={"channels": 1, "size": 32})],
)
# Package with create_candidate(...) and evaluate with custom model + gate dataset:
# evaluate_candidate(cand_dir, gate_config=..., model=MyGrayscaleNet(), dataset=my_gate_ds, preprocess_spec=pp)
```

---

## 10. Security & Trust Boundaries

- **Safetensors weights only:** ModelShip uses Safetensors for PyTorch weights and never calls unrestricted `pickle.load()` on untrusted candidate artifacts.
- **Zero code execution during inspection:** `verify_candidate`, `load_manifest`, and `read_candidate_reports` parse validated JSON schemas and compute SHA-256 digests only.
- **Custom Python model trust boundary:** Built-in architectures are reconstructed from validated `training_config.json`; arbitrary user `nn.Module` classes must be supplied explicitly in Python code via `model=` rather than dynamically imported from untrusted manifest strings.
- **Integrity vs. authentication:** Matching SHA-256 digests prove artifact integrity relative to a trusted expected value; they do not provide cryptographic signature authentication.

---

## 11. Current Limitations

- Only PyTorch models with Safetensors checkpoints are currently supported.
- ONNX export, release publishing, cryptographic attestations, serving, monitoring, and rollback belong to subsequent milestones.
