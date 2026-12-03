# Safe Rollback Execution Engine

ModelShip separates **Rollback Authorization** (`POST /v1/rollbacks/authorize`) from **Rollback Execution** (`POST /v1/rollbacks/{rollback_id}/execute`) so every environment rollback is audited, cryptographically verified, concurrency-locked, and failure-safe.

## End-to-End Rollback Flow

### 1. Authorization (`POST /v1/rollbacks/authorize`, `rollbacks:authorize`)

- Requires `confirm=True` and non-empty `reason`.
- Validates optional team separation of duties (`approved_by != requested_by`).
- Verifies target release exists, is not `CREATED` or `REVOKED`, passes `verify_release_receipt` against active `TrustPolicy`, and matches the model family currently deployed.
- Writes durable immutable authorization receipt to `.modelship/artifacts/releases/rollbacks/<rollback_id>.json` + `.sha256` AND persists `cp_rollback_records` with `auth_status="APPROVED"` and `execution_status="NOT_EXECUTED"`.

### 2. Safe Transactional Execution (`POST /v1/rollbacks/{rollback_id}/execute`, `rollbacks:execute`)

Execution executes strictly through the following safety gates:

1. **Confirmation Check**: Rejects requests unless `confirm=True`.
2. **Atomic Lock Acquisition (`RollbackRepository.claim_execution`)**:
   - Rejects `REVOKED`, `CONSUMED`/`SUCCEEDED` (no replay!), or `IN_PROGRESS` authorizations with `409 Conflict`.
   - Enforces PostgreSQL partial unique index `uq_cp_rollback_env_in_progress` on `(target_environment) WHERE execution_status = 'IN_PROGRESS'`, preventing concurrent rollbacks to the same environment.
3. **Authorization Receipt Integrity Check**:
   - Re-hashes `<rollback_id>.json` on disk and verifies exact SHA-256 match against `cp_rollback_records.authorization_sha256`.
4. **Target Release & Signature Re-Verification**:
   - Re-checks `load_release` (`!= REVOKED`, `!= CREATED`) and executes `verify_release_receipt` under server `TrustPolicy` (request payloads cannot weaken trust policy).
5. **Deployment Package Verification**:
   - Resolves the requested `package_id` (or latest package matching `(target_release_id, target_environment)`) and runs `verify_deployment_package`.
6. **Target Runtime Startup & Readiness Confirmation**:
   - Starts the verified target package via `RuntimeController` and waits for readiness (`/health/ready` on live serving runtimes).
   - **Failure Preservation**: If runtime startup/readiness fails, the currently active deployment remains `ACTIVE` and untouched, `cp_rollback_records` is finalized as `execution_status="FAILED"` with error details, and an audit failure event is persisted.
7. **Switchover & Finalization**:
   - Stops previous runtime process cleanly (if running), marks previous deployment `SUPERSEDED`, updates environment active release metadata without mutating immutable release receipts, transitions `cp_rollback_records` to `auth_status="CONSUMED"`, `execution_status="SUCCEEDED"`, and writes a `rollback.execute` audit entry.

## Recovery Behavior

- **Pre-Switchover Runtime Failure**: If step 6 (`RuntimeController.start`) fails, the rollback is recorded as `execution_status="FAILED"` with `auth_status="APPROVED"` preserved and the prior `ACTIVE` deployment left untouched. Once the underlying packaging/runtime issue is resolved, the operator can retry `POST /v1/rollbacks/{rollback_id}/execute` cleanly (or authorize a new rollback).
- **Replay & Revocation Protection**: Once `SUCCEEDED` (`auth_status="CONSUMED"`) or `REVOKED`, any further execution attempt with that `rollback_id` fails deterministically with `409 Conflict`.
- **Crashed `IN_PROGRESS` Recovery**: Because `uq_cp_rollback_env_in_progress` prevents concurrent rollbacks per environment, a hard OS/container kill mid-execution requires an administrator to inspect runtime state (`GET /v1/deployments/active` and target host health) before marking the orphaned `IN_PROGRESS` record `FAILED` in PostgreSQL.
