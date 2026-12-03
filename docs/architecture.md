# ModelShip Architecture

ModelShip manages the ML release lifecycle:

`Train → Package → Validate → Release → Deploy → Monitor → Rollback`

## Milestone 1: Project Foundation

- `modelship.config` — Environment-based configuration (`MODELSHIP_*` variables and `.env` support).
- `modelship.exceptions` — Custom exception hierarchy rooted at `ModelShipError`.
- `modelship.logging` — Structured logging (`console` and `json` formatters).
- `modelship.version` — Package version resolution.
- `modelship.cli` — Typer CLI (`mship`) with `version` and `doctor` commands.

## Milestone 2: Core Contracts & Artifact Integrity

### Data Contracts (`modelship.contracts`)

All contracts inherit from `ModelShipContract` (Pydantic 2, `extra="forbid"`, `frozen=True`, `schema_version="1.0.0"`):

- `ArtifactMetadata`: relative POSIX path, 64-char lowercase SHA-256, `size_bytes`, `media_type`
- `FeatureSpec` / `ModelIOSpec`: typed input/output tensor or feature signatures
- `PreprocessStep` / `PreprocessSpec`: deterministic preprocessing pipeline specification
- `DatasetMetadata`: dataset version, format, row/column counts, and `ArtifactMetadata`
- `ModelMetadata`: model name, version, framework, task, and `ModelIOSpec`
- `CandidateManifest`: binds `candidate_id`, `ModelMetadata`, `DatasetMetadata`, `PreprocessSpec`, `checkpoint: ArtifactMetadata`, and `extra_artifacts`

### Restricted Canonical JSON (`modelship.contracts.canonical_json`)

- **Supported subset:** `dict` (string keys, sorted lexicographically), `list`/`tuple`, `str` (NFC-normalized only), `int` (excluding `bool`), `bool`, `None`.
- **Rejected:** `float` (including `NaN`, `Infinity`, `-Infinity`), non-NFC Unicode strings, and unsupported Python types.
- **Note:** This is a strict, deterministic subset designed for contract hashing and is **not** full RFC 8785 (JCS).

### Reusable SHA-256 Hashing (`modelship.hashing`)

- `hash_file(path)` streams files in 64 KiB chunks.
- `hash_directory(path)` normalizes relative paths to POSIX `/` separators, sorts entries lexicographically, and hashes `(relative_posix_path, size_bytes, file_sha256)` — never timestamps or absolute paths.
- `verify_file_hash(path, expected_sha256)` enforces checksum matches and raises `ArtifactIntegrityError` on missing files or mismatches.

### Candidate Manifest Integrity (`modelship.candidate.manifest`)

- `save_manifest(manifest, path)` writes canonical JSON in UTF-8.
- `load_manifest(path)` reads and validates `CandidateManifest`.
- `validate_manifest_integrity(manifest_path, base_dir=None)` verifies the manifest schema, guards against path traversal, and verifies file existence, byte size, and SHA-256 for the checkpoint and any extra artifacts.

### CLI Examples

```powershell
mship hash file .\artifacts\model.bin
mship hash directory .\artifacts
mship candidate validate .\candidates\cand-001\manifest.json
```

## Further Milestone Guides

- [Data Pipeline](data_pipeline.md)
- [Training Pipeline](training_pipeline.md)
- [Experimentation Framework](experiments.md)
- [Candidates & Quality Gates](candidates_and_gates.md)
- [Release Engineering & Signed Receipts](release_engineering.md)
- [Deployment, ONNX Export & FastAPI Serving](deployment_and_serving.md)
- [Monitoring, Observability & Drift Detection](monitoring_and_observability.md)
