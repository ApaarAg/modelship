# ModelShip Release Engineering, Receipts, Signing & Authorization (Milestone 6)

## 1. Architecture Overview

ModelShip owns its release lifecycle, canonical receipt contracts, and authorization logic directly under `src/modelship/receipts/`. External platforms (GitHub Releases, GitHub Actions, GitHub Artifact Attestations) serve as transport and cryptographic trust evidence—never as a replacement for ModelShip's release contracts or state machine.

```text
Candidate (PASS) ──▶ create_release() ──▶ CREATED
                                            │
                                            ▼  verify_release()
                                         VERIFIED ──▶ revoke_release() ──▶ REVOKED
                                            │
                                            ▼  authorize_promotion(..., activate=True) / activate_release()
                                          ACTIVE (in env pointer) ──▶ REVOKED
                                            │
                                            ▼  (newer release activated in same env)
                                        SUPERSEDED
```

---

## 2. Candidate-to-Release Lifecycle

A release can **only** be created from a candidate whose:

1. `verify_candidate()` passes all artifact integrity checks (`manifest.json`, checkpoint SHA-256, `preprocess_spec.json`).
2. `gate_report.json` and `quality_decision.json` are both present and record `decision == "PASS"`.
3. `gate_report.checkpoint_sha256` matches `manifest.checkpoint.sha256`.

`create_release()` never duplicates large model weight files into the release directory and never activates a release automatically.

### Release Storage Layout

```text
.modelship/releases/
├── .releases.lock
├── environments/
│   └── staging.json              # Active release pointer per environment
├── promotions/
│   └── promo-staging-<id>.json   # Durable PromotionAuthorization + .sha256
├── rollbacks/
│   └── rb-staging-<id>.json      # Durable RollbackAuthorization + .sha256
└── <release_id>/
    ├── release.json              # Mutable ReleaseRecord (status, updated_at, revoked_*)
    ├── receipt.json              # Immutable canonical JSON ReleaseReceipt (never overwritten)
    ├── receipt.sha256            # Hex SHA-256 digest of canonical receipt.json bytes
    ├── signature.json            # Optional detached Ed25519 SignatureEnvelope
    └── attestation.json          # Optional GitHub Artifact Attestation evidence summary
```

---

## 3. Canonical Release Receipt Schema

`ReleaseReceipt` extends `ModelShipContract` (`extra="forbid"`, `frozen=True`) and uses restricted canonical JSON (RFC-style deterministic key sorting, compact formatting, **no floating-point numbers**, and **no self-embedded digest**).

- Floating metrics (e.g., `accuracy=0.7935`) are encoded deterministically as integer basis points (`accuracy_bps = 7935`, scale `10000`) in `metrics_scaled`, and size/latency thresholds as exact bytes/microseconds in `applied_requirements`.
- Any edit to any field in `receipt.json` changes `SHA-256(receipt.to_canonical_bytes())` and causes `receipt.sha256` and any signature over `receipt.json` to fail verification cleanly.

### Example `receipt.json`

```json
{"applied_requirements":{"max_model_size_bytes":67108864,"min_accuracy_bps":7000},"artifact_relative_path":"artifacts/best.safetensors","artifact_sha256":"<64-hex>","artifact_size_bytes":44831292,"candidate_id":"pets-smoke-rc1","candidate_manifest_sha256":"<64-hex>","created_at":"2026-12-02T17:10:00+00:00","gate_decision":"PASS","gate_metric_scale":10000,"gate_report_sha256":"<64-hex>","metrics_scaled":{"accuracy_bps":7935,"macro_f1_bps":7812},"model_metadata":{"framework":"pytorch","io_spec":{...},"model_version":"1.0.0","name":"pets-resnet18","schema_version":"1.0.0","task":"classification"},"preprocess_spec_sha256":"<64-hex>","release_created":true,"release_id":"rel-1.0.0","release_version":"1.0.0","run_id":"smoke-real","schema_version":"1.0.0","software_version":"0.1.0","verification_passed":true}
```

---

## 4. Receipt Digest & Verification States

`verify_release_receipt()` and `verify_release()` perform independent, fail-closed checks and return `ReceiptVerificationResult` with one of three statuses:

- **`VALID`**: Receipt parses cleanly, `SHA-256(canonical receipt)` matches `receipt.sha256` (if present), `candidate_dir` stays safely inside its root (rejects `..` traversal and symlinks escaping root), `manifest.json`, checkpoint weights (`sha256` + `size_bytes`), `preprocess_spec.json`, and `gate_report.json` (`PASS`) all match receipt digests, and any required signature/attestation passes.
- **`INVALID`**: Tampering, schema violation, SHA-256 or byte-size mismatch, path traversal/symlink escape, invalid signature, untrusted/revoked key (when required or revoked), or non-`PASS` gate evidence.
- **`INCOMPLETE`**: Referenced artifact/evidence files, public verification keys, missing signature when `require_signature=True`, missing attestation when `require_attestation=True`, or unavailable verification tooling (`gh` CLI) without signs of tampering.

Only `VALID` transitions a `CREATED` release to `VERIFIED`. `INVALID` or `INCOMPLETE` never marks a release `VERIFIED` and never promotes/activates it.

---

## 5. Ed25519 Signing & Cryptographic Trust Separation

ModelShip uses asymmetric **Ed25519** (`cryptography`) detached signatures stored in `signature.json` (`SignatureEnvelope`), signing `receipt.to_canonical_bytes()` and recording `receipt_sha256`.

Verification explicitly separates **cryptographic validity** from **operational trust**:

| Concept | Question Answered | Field in Result |
| --- | --- | --- |
| `signature_valid` | Does `signature.json` mathematically verify under the referenced public key? | `bool \| None` |
| `signature_trusted` | Is that `key_id` registered, `status == "active"`, and byte-matching in `TrustPolicy`? | `bool \| None` |

A signature produced by a valid but untrusted local key yields `signature_valid=True, signature_trusted=False` and is **rejected (`INVALID`)** when `TrustPolicy.require_signature=True`. Key lifecycle statuses have distinct semantics: **`revoked` keys** are always rejected (even when `require_signature=False`) and cannot sign or verify; **`retired` keys** are blocked from signing new releases (`sign_receipt` rejects retired keys) and cannot be un-retired after revocation, while remaining valid for verifying historical signatures created at or before `retired_at` (`signature_trusted=True`) so historical releases and rollbacks remain verifiable. All release, candidate (`gate_integrity.json`), and `release.json` metadata fields are cross-checked against canonical receipts so unsigned metadata edits fail verification.

---

## 6. Key Management & Trust Policy

Keys live outside release bundles (`keys/<key_id>.private.pem`, `keys/<key_id>.public.pem`, `keys/<key_id>.meta.json`).

- Private keys are **never** printed to CLI output, logged, returned in `KeyMetadata`, committed to Git (`.gitignore` excludes `keys/` and `*.private.pem`), or placed inside releases/candidates.
- `TrustPolicy` (`.modelship/trust/trust_policy.json` by default) stores trusted public keys and enforcement flags (`require_signature`, `require_attestation`, `attestation_repo`, `attestation_owner`, `attestation_workflow`).
- Keys can be generated untrusted first, explicitly trusted (`mship release keys trust`), integrity-checked (`mship release keys verify`), or retired/revoked (`mship release keys revoke`).

---

## 7. Local Signing vs. Production Trust

| Aspect | Local Developer Signing (`signer_mode="local"`) | Production / CI Trust (`signer_mode="ci"` + Attestations) |
| --- | --- | --- |
| Key Custody | Local operator filesystem (`0600` on POSIX; user ACLs on Windows) | Ephemeral CI OIDC / HSM / KMS signing identity |
| Trust Anchor | Explicit local `TrustPolicy` | Org-pinned `TrustPolicy` + GitHub Artifact Attestations |
| Guarantees | Tamper detection & receipt integrity | Build provenance (`--repo`, `--signer-workflow`) + transparency log |

Local signing demonstrates receipt authenticity on one workstation, **not** build isolation or enterprise non-repudiation.

---

## 8. GitHub Artifact Attestations (`AttestationProvider`)

`modelship.receipts.attestations` defines an abstract `AttestationProvider` interface so external provenance backends are swappable and testable without network access:

- **`GitHubCLIAttestationProvider`**: Invokes `gh attestation verify` cleanly via `subprocess.run` (Windows-safe list args, no shell interpolation), supporting `--repo`, `--owner`, `--signer-workflow`, and `--bundle` for offline bundle verification, and enforcing normalized repository/owner/workflow identity checks on parsed certificates.
- Missing `gh` CLI or unauthenticated/offline environments return `INCOMPLETE` when optional and fail closed (`INVALID`) when `require_attestation=True`.
- `TrustPolicy(require_attestation=True)` defaults `allow_cached_attestation=False`. Unverified local `attestation.json` files never satisfy strict attestation verification (`INVALID`); verification enforces exact `attestation_owner`, `attestation_repo`, strict `attestation_workflow` matching, and `receipt_sha256` binding against a live `gh attestation verify` check or signed offline Sigstore bundle.

---

## 9. Release State Transitions & Concurrency Safety

Allowed `ReleaseRecord.status` states:

- `CREATED` → `VERIFIED` (on `verify_release()` returning `VALID`) or `REVOKED`
- `VERIFIED` → `ACTIVE` (on `activate_release()` / `authorize_promotion(..., activate=True)`) or `REVOKED`
- `ACTIVE` → `SUPERSEDED` (when a newer release is activated in the same environment) or `REVOKED`
- `SUPERSEDED` → valid target for rollback authorization (`REVOKED` releases cannot be promoted, activated, or rolled back to)
- `REVOKED` → terminal; preserves immutable `receipt.json` intact

All state mutations use `exclusive_file_lock` (`msvcrt.locking` on Windows, `fcntl.flock` on POSIX) plus `os.replace` atomic writes via temporary sibling files.

---

## 10. Promotion Authorization & Solo-Developer Mode

`authorize_promotion()` checks:

1. Explicit operator confirmation (`confirm=True` / `--confirm`).
2. Non-empty `--reason` and valid target environment in `AuthorizationPolicy.allowed_environments`.
3. `status == "VERIFIED"` (never `CREATED` or `REVOKED`) and fresh `verify_release_receipt(...) == VALID`.
4. Rejects replacing a newer active release with an older release (`AuthorizationError` — must use rollback instead).
5. Rejects duplicate active promotions.

### Honest Solo-Developer Mode vs. Team Policy Hooks

- **Solo Mode (`AuthorizationPolicy(mode="solo")`)**: Records `requested_by`, `approved_by`, and `executed_by`, explicitly setting `solo_mode=True` and `separation_of_duties_enforced=False`. It provides auditability and accidental-action confirmation, **not** multi-person separation of duties.
- **Team Mode (`AuthorizationPolicy(mode="team", require_distinct_approver=True)`)**: Default policy in Control Plane (`MODELSHIP_CP_AUTHORIZATION_POLICY_MODE=team`), enforced server-side from JWT identities so `approved_by` must differ from `requested_by` and cannot be overridden by client payloads.

---

## 11. Rollback Authorization Scope

`authorize_rollback()` creates a durable, SHA-256-indexed `RollbackAuthorization` (`rollbacks/<rb_id>.json`):

- Validates `--confirm`, non-empty `--reason`, verified/non-revoked target release, independent receipt re-verification (`VALID`), target is not already active, and model name compatibility (`current.model_metadata.name == target.model_metadata.name`).
- Records `previous_promotion_id`, `current_active_release_id`, `target_release_id`, and `target_release_receipt_sha256`.
- **Does NOT** execute live deployment traffic shifting and **does NOT** mutate any historical `receipt.json`.

---

## 12. CLI Examples

```powershell
# 1. Generate and trust a local Ed25519 signing key
mship release keys generate local-dev --trust --note "Local developer key"
mship release keys list
mship release keys verify local-dev

# 2. Create release & inspect canonical receipt
mship release create .modelship/artifacts/candidates/pets-smoke-rc1 --version 1.0.0 --release-id rel-1.0.0
mship release receipt rel-1.0.0

# 3. Sign & verify receipt with strict signature enforcement
mship release sign rel-1.0.0 --key-id local-dev
mship release verify rel-1.0.0 --require-signature

# 4. Authorize promotion & activate staging
mship release promote rel-1.0.0 --environment staging --reason "Gate PASS 79.35%" --confirm --activate --require-signature
mship release active --environment staging

# 5. Authorize rollback to an earlier verified/superseded release (after activating v2)
mship release rollback authorize rel-1.0.0 --environment staging --reason "Staging latency regression" --confirm
```

---

## 13. Python SDK Examples

```python
import modelship

key = modelship.generate_signing_keypair("local-dev", trust_key=True)
record = modelship.create_release(
    ".modelship/artifacts/candidates/pets-smoke-rc1",
    release_version="1.0.0",
    release_id="rel-1.0.0",
)
modelship.sign_receipt("rel-1.0.0", key_id=key.key_id)

policy = modelship.load_trust_policy().model_copy(update={"require_signature": True})
verified, result = modelship.verify_release("rel-1.0.0", trust_policy=policy)
assert verified.status == "VERIFIED" and result.status == "VALID"

promo = modelship.authorize_promotion(
    "rel-1.0.0",
    target_environment="staging",
    reason="Verified gate PASS",
    confirm=True,
    activate=True,
    trust_policy=policy,
)
```

---

## 14. Security Assumptions & Local Storage Limitations

- **Local filesystem trust boundary:** ModelShip stores release records, receipts, trust policy, and lock files on local storage. An attacker with local write access to both `.modelship/releases/` and `.modelship/trust/` could replace keys and receipts simultaneously; external CI attestations (`gh attestation verify`) and off-host artifact registries mitigate this in production.
- **File locking scope:** `exclusive_file_lock` coordinates concurrent ModelShip processes on the same local host (tested on Windows `msvcrt.locking` and POSIX `fcntl.flock`). It does not provide distributed locking across shared network filesystems (NFS/SMB without flock).
- **Private key protection:** Private keys are written unencrypted PKCS#8 PEM locally inside `keys/` (gitignored, POSIX `0600`) for frictionless solo CLI workflows; production keys should live in CI secrets, KMS, or hardware tokens.
