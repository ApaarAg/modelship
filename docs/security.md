# ModelShip Security Architecture

This document summarizes the implemented security controls across authentication, RBAC, cryptographic release signing, HTTP hardening, container permissions, and configuration validation.

---

## 1. Authentication & Session Security
- **Password Hashing:** Salted RFC 7914 `scrypt` (`N=16384`, `r=8`, `p=1`, `dklen=32`) with constant-time comparison (`secrets.compare_digest`). `verify_password()` bounds `N` (`1024..2^20`, power of 2), `r` (`1..32`), `p` (`1..16`), and digest length (`16..128`) to prevent malformed-hash DoS.
- **Access & Refresh Tokens:** HS256 JWTs (`sub`, `username`, `role`, `sid`, `iss`, `iat`, `exp`, `jti`) paired with opaque SHA-256-hashed refresh tokens in `cp_refresh_sessions`.
- **Live Session & Role Verification:** Every request re-checks the live `cp_users` (`is_active`, `role`) and `cp_refresh_sessions` (`revoked_at`, `expires_at`) rows in PostgreSQL so logout and role demotion take effect immediately.

---

## 2. RBAC & Separation of Duties (SoD)
- **Roles:** `viewer` (read-only) → `operator` (candidates, releases, exports, deployments, monitoring labels/alerts) → `approver` (signing, promotion, revocation, rollback authorization/execution, user management, audit logs).
- **Server-Derived Actor Identity:** Approval and rollback requests always bind `requested_by` / `approved_by` from the authenticated JWT actor—never from client request bodies.
- **Team SoD Enforcement:** `MODELSHIP_CP_AUTHORIZATION_POLICY_MODE=team` requires `approved_by != requested_by`. `staging` and `production` environments reject `require_distinct_approver=False` at startup.

---

## 3. Cryptographic Release Signing & Trust Policy
- Releases serialize to canonical float-free JSON (`ReleaseReceipt`) and are signed with **Ed25519** detached signatures.
- `TrustPolicy` tracks active, retired, and revoked keys (`trust_policy.json`). Both `mship release sign` CLI and Control Plane signing reject absent, malformed, retired, or revoked keys.
- Cached GitHub Artifact Attestations fail closed by default.

---

## 4. HTTP, Rate-Limiting & Input Hardening
- **Security Headers:** Both Control Plane and Serving APIs emit `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, and `X-Request-ID` (including on early `413` responses).
- **Rate Limiting:** PostgreSQL-backed sliding-window limiter (`cp_rate_limit_events`) with `pg_advisory_xact_lock` protects `/v1/auth/login`, `/v1/auth/refresh`, and mutation routes across replicas, failing closed (`503`) on DB outage.
- **Decompression-Bomb Guard:** Serving preprocessing enforces `max_request_bytes`, `max_batch_size`, and `max_image_pixels` (`25,000,000` default) before decoding pixel buffers.
- **Path Traversal Protection:** `ArtifactStore` validates identifiers and rejects nested symlinks outside `MODELSHIP_CP_ARTIFACTS_DIR`.

---

## 5. Production Startup Validation & Log Redaction
- **`ControlPlaneSettings` (`staging`/`production`):** Requires `>=32`-char non-placeholder, non-low-entropy JWT secret, rejects wildcard CORS (`*` with credentials or `https://*.domain`), rejects non-`http(s)` CORS schemes, and rejects placeholder DB passwords (`modelship_local_dev_pw`, etc.) in `production`.
- **`ServingSettings` (`production`):** Requires `require_signature=True`, `>=16`-char non-placeholder `monitoring_auth_token` when metrics/summaries are enabled, and rejects placeholder DB passwords.
- **Log & Audit Redaction:** Both `AuditService` and `modelship.logging` recursively redact sensitive keys (`password`, `secret`, `token`, `private_key`, `authorization`, `api_key`, etc.) and mask embedded URL credentials (`://user:pass@host` → `://user:***@host`).
- **Containers:** `Dockerfile` and `Dockerfile.control_plane` both run as non-root user `modelship` (`uid 10001`).
