# ModelShip System Design

This document explains ModelShip's end-to-end system design, transaction boundaries, trade-offs, and practical interview discussion points based on the actual codebase.

---

## 1. Design Goals & Non-Goals

- **Goals:**
  - Deterministic, cryptographically verifiable ML release engineering (`Train → Package → Gate → Sign → Approve → Export → Deploy → Predict → Monitor → Rollback`).
  - Strict isolation between heavy ML/training dependencies (`torch`, `torchvision`, `mlflow`) and production inference serving (`onnxruntime`, `fastapi`, `psycopg`).
  - PostgreSQL-backed durability without requiring external message brokers (Redis/RabbitMQ/Kafka) in the core stack.
  - Server-enforced RBAC, Separation of Duties (SoD), and append-only auditability.
- **Non-Goals (Current):**
  - Distributed multi-node artifact object storage (currently local/shared POSIX filesystem).
  - Automatic self-healing rollbacks triggered by alerts (rollbacks require explicit authorization and cutover verification).

---

## 2. Core Architectural Pillars

### A. Control Plane vs. Inference Plane Separation
- **Control Plane (`modelship.control_plane.app:app`, port `8001`):** Handles auth, RBAC, approvals, experiment/candidate metadata, ONNX export, deployment orchestration, monitoring evaluations, and job queueing.
- **Inference Serving (`modelship.serve.app:app`, port `8000`):** Runs inside a minimal multi-stage image (`Dockerfile`) with `requirements-serve.txt`. An automated import-isolation check verifies `torch`, `torchvision`, `mlflow`, `scipy`, `jwt`, and `modelship.control_plane` are never imported.

### B. Authoritative PostgreSQL State & Transaction Boundaries
- **Single Active Deployment Invariant:** Partial unique index `uq_deployments_env_active` (`deployments(environment) WHERE status = 'ACTIVE'`) guarantees at most one active deployment per environment at the database level.
- **Single In-Flight Rollback Invariant:** Partial unique index `uq_cp_rollback_env_in_progress` prevents concurrent rollback races in the same environment.
- **Single-Use Approvals:** `cp_approval_requests` enforces `expires_at` and atomic consumption (`mark_consumed()`), rejecting replays (`409 Conflict`) and self-approvals (`403 Forbidden`) when `authorization_policy_mode = "team"`.

### C. Durable Job Queue Without External Brokers
- `cp_background_jobs` implements a PostgreSQL-backed queue using `SELECT ... FOR UPDATE SKIP LOCKED`.
- Transactions are kept short: claim row → commit → execute PyTorch evaluation outside any open DB transaction → renew lease via heartbeat thread → commit completion or exponential-backoff retry.
- Guarantees **at-least-once execution**; handlers must be idempotent.

---

## 3. System-Design Interview Q&A

### Q1: Why use PostgreSQL (`SKIP LOCKED`) instead of Celery + Redis?
- **Answer:** ModelShip's async workload is low-volume, heavy ML gate/export jobs rather than high-throughput sub-millisecond messaging. Reusing PostgreSQL eliminates Redis/RabbitMQ operational overhead, keeps job state transactionally consistent with `cp_candidates` and `cp_audit_logs`, and still supports multi-worker horizontal scaling and expired-lease recovery.
- **When to migrate:** At >1,000 jobs/sec or when sub-10ms dispatch latency is required.

### Q2: How do you prevent a bad rollback from taking down production inference?
- **Answer:** Cutover starts and health-checks (`/health/ready`) the replacement runtime *before* stopping the previously active runtime. If startup or readiness fails, the existing active deployment remains `ACTIVE` and continues serving on its original port, while `complete_execution()` records the failed rollback without masking the original error.

### Q3: How is Separation of Duties (SoD) enforced against a compromised frontend?
- **Answer:** Identity is derived strictly from the validated Bearer JWT (`sub`, `sid`) and live `cp_users`/`cp_refresh_sessions` DB rows—never from client-supplied `actor_id` fields. `team` mode enforces `approved_by != requested_by` on the server and rejects `require_distinct_approver=False` at startup in `staging`/`production`.

### Q4: How do you protect multi-replica Control Plane rate limits without Redis?
- **Answer:** `SlidingWindowRateLimiter` stores events in `cp_rate_limit_events` and acquires `pg_advisory_xact_lock(hashtext(:key))` inside the check-prune-insert transaction. On database outage, it fails closed with `HTTP 503` rather than bypassing security limits.
