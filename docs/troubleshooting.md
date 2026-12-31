# ModelShip Troubleshooting & Operational Runbook

---

## 1. Control Plane Startup Fails with `ValidationError`
- **Cause:** `MODELSHIP_CP_ENVIRONMENT` is `staging` or `production` and a required security setting is missing or weak.
- **Fix:** Set a `>=32`-character high-entropy `MODELSHIP_CP_JWT_SECRET` (or existing `MODELSHIP_CP_JWT_SECRET_FILE`), avoid placeholder DB passwords (`modelship_local_dev_pw`), keep `MODELSHIP_CP_REQUIRE_DISTINCT_APPROVER=true` in `team` mode, and avoid wildcard CORS origins.

## 2. Serving Startup Fails in `production`
- **Cause:** `ServingSettings` enforces signature verification and authenticated monitoring in `production`.
- **Fix:** Set `MODELSHIP_SERVE_REQUIRE_SIGNATURE=true`, configure `MODELSHIP_SERVE_TRUST_POLICY_PATH` / `MODELSHIP_SERVE_KEYS_DIR`, and set a `>=16`-char `MODELSHIP_SERVE_MONITORING_AUTH_TOKEN`.

## 3. `/health/ready` Returns `503 Service Unavailable`
- **Cause:** PostgreSQL is unreachable or Alembic migrations (`0001`–`0007`) have not been applied.
- **Fix:** Check `docker compose ps`, verify `MODELSHIP_CP_DATABASE_URL`, and run `.venv\Scripts\alembic.exe upgrade head`.

## 4. Candidate Gate Jobs Stay `QUEUED`
- **Cause:** No `mship worker run` process is running against PostgreSQL.
- **Fix:** Start a worker (`docker compose --profile control-plane up -d worker` or `.venv\Scripts\mship.exe worker run`).

## 5. Worker Logs `worker_startup_recovery_error`
- **Cause:** PostgreSQL was temporarily unreachable when the worker started.
- **Behavior:** The worker stays alive and retries lease recovery automatically on its poll interval once PostgreSQL recovers.

## 6. HTTP `409 Conflict` on Promotion or Rollback
- **Cause:** Single-use `cp_approval_requests` row already consumed/expired, or an in-progress rollback (`uq_cp_rollback_env_in_progress`) is already running in that environment.
- **Fix:** Request a new approval from a distinct `operator` and have a distinct `approver` authorize it.
