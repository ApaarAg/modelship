# ModelShip Failure Recovery & Resilience

This document describes ModelShip's implemented failure-handling mechanisms, all verified by automated unit and PostgreSQL 16 integration tests (`tests/control_plane/test_resilience_and_recovery.py`, `tests/control_plane/test_postgres_integration.py`, `tests/control_plane/test_m12_security_hardening.py`).

---

## 1. Failure-Recovery Flow Overview

```mermaid
flowchart TD
    DBDown["PostgreSQL Outage"] -->|Control Plane| FailClosed["Rate Limiter: HTTP 503<br/>/health/ready: HTTP 503"]
    DBDown -->|Worker Startup/Loop| RetryLoop["Log Warning & Retry in Recovery Loop"]
    Crash["Worker Crash Mid-Job"] -->|Lease Expires| Recover["Another Worker Calls<br/>recover_leases_once()"]
    Recover -->|attempts < max| Requeue["Requeue with Backoff<br/>(lease_recoveries_total++)"]
    Recover -->|attempts >= max| TermFail["Terminal FAILED<br/>(error_code preserved)"]
    RBFail["Rollback Startup Fails"] -->|Pre-Cutover Check| Preserve["Keep Existing ACTIVE Deployment<br/>& Original Serving Port"]
```

---

## 2. Verified Failure Scenarios

| Failure Scenario | Implemented Safeguard | Verification Evidence |
| :--- | :--- | :--- |
| **PostgreSQL outage during API calls** | `SlidingWindowRateLimiter` fails closed (`HTTP 503`); `/health/ready` returns `503` (`database_healthy=false`) | `test_rate_limit_fails_closed_503_on_db_outage`, `test_control_plane_readiness_reports_unreachable_database` |
| **PostgreSQL outage at worker startup** | `JobWorker.run_forever()` catches startup recovery errors and continues polling | `test_worker_run_forever_survives_startup_db_outage` |
| **Worker crash after claiming job** | `recover_expired_leases()` requeues expired `RUNNING` rows; `cp_job_metric_counters` increments | `test_pg_worker_crash_lease_expiry_recovery_and_max_retries` (PG16) |
| **Repeated job failures** | Exponential backoff up to `max_attempts`, then terminal `FAILED` with `error_code` | `test_pg_worker_crash_lease_expiry_recovery_and_max_retries` (PG16) |
| **Duplicate job submissions** | Unique `idempotency_key` in `cp_background_jobs` prevents duplicate execution | `test_durable_jobs_and_worker.py` |
| **Control Plane restart mid-operation** | Jobs, sessions, deployments, and approvals persist in PostgreSQL | `test_pg_control_plane_restart_preserves_queued_jobs` (PG16) |
| **Rollback replacement fails startup** | Replacement is health-checked before stopping existing runtime; previous `ACTIVE` stays up | `test_p05_rollback_failure_preserves_existing_active_runtime` |
| **Concurrent deployment/approval/rollback** | `uq_deployments_env_active`, `uq_cp_rollback_env_in_progress`, atomic `mark_consumed()` | `test_postgres_integration.py` (`threading.Barrier` on PG16) |
| **Approval persistence failure** | Receipt cleanup + no disk resurrection of failed authorizations | `test_rollback_and_promotion_persistence_failure_cleanup_and_no_resurrection` |

---

## 3. PostgreSQL Backup & Tested Restoration

Verified on PostgreSQL 16 (`modelship_deploy` → `modelship_backup.dump` → `modelship_restore_verify`) with exact row-count parity (`deployments`, `cp_users`, `cp_releases`, `cp_background_jobs`, `cp_audit_logs`):

```bash
# Backup
docker compose exec -T postgres pg_dump -U modelship -d modelship_deploy -F c -f /tmp/modelship_backup.dump

# Restore to isolated verification database
docker compose exec -T postgres psql -U modelship -d postgres -c "CREATE DATABASE modelship_restore_verify OWNER modelship;"
docker compose exec -T postgres pg_restore -U modelship -d modelship_restore_verify --no-owner /tmp/modelship_backup.dump
```
