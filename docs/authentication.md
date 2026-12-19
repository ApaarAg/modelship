# Control Plane Authentication & Session Security

## Credential & Token Architecture

ModelShip Control Plane implements stateless request verification coupled with **stateful session revocation** in PostgreSQL:

1. **Password Storage (`RFC 7914 Scrypt`)**:
   - Passwords are hashed using Python stdlib `hashlib.scrypt` (`n=2^14`, `r=8`, `p=1`) with per-user 16-byte random salts (`scrypt$16384$8$1$<salt>$<digest>`).
   - Verified with constant-time `hmac.compare_digest`.
2. **Short-Lived JWT Access Tokens (`HS256`)**:
   - Signed with `PyJWT` (`HS256`) using `MODELSHIP_CP_JWT_SECRET` (minimum 32 characters enforced in staging/production).
   - Claims: `sub` (user ID), `username`, `role`, `sid` (session ID), `iss` (`modelship-control-plane`), `typ="access"`, `iat`, `exp` (default 900 seconds), `jti`.
3. **Opaque Rotating Refresh Sessions (`cp_refresh_sessions`)**:
   - Refresh tokens are cryptographically random (`secrets.token_urlsafe(48)`).
   - Only their **SHA-256 hash** is stored in `cp_refresh_sessions`.
   - `POST /v1/auth/refresh` atomically **revokes the presented refresh session** and issues a fresh access/refresh token pair. Reusing an old refresh token fails immediately (`401`).
4. **Immediate Revocation on Logout (`POST /v1/auth/logout`)**:
   - Revokes the `cp_refresh_sessions` row identified by `sid` (`revoked_at = now`).
   - Every authenticated request verifies both the JWT signature AND that the referenced `sid` is active (`revoked_at IS NULL` and unexpired) and `cp_users.is_active == True`. Logging out immediately invalidates active access JWTs.

## Authentication Endpoints

- `POST /v1/auth/login` — Exchange `username` + `password` for `access_token`, `refresh_token`, `expires_in`, and `user` profile.
- `POST /v1/auth/refresh` — Rotate a valid `refresh_token` for a new token pair.
- `POST /v1/auth/logout` — Revoke the current session (requires `Authorization: Bearer <access_token>`).
- `GET /v1/auth/me` — Inspect the authenticated user's profile and granted RBAC permissions.
- `POST /v1/auth/users` — Provision new Control Plane users (requires `users:manage` / `approver`).

## Abuse Controls & Scope Limitations

- **Atomic Refresh Rotation & Constant-Cost Login**: `POST /v1/auth/refresh` atomically revokes the presented session via conditional `UPDATE ... WHERE revoked_at IS NULL` so concurrent refresh requests cannot replay the same token. `POST /v1/auth/login` always executes Scrypt verification (using a dummy digest for missing/inactive users) to avoid timing leaks.
- **Shared PostgreSQL Sliding-Window Rate Limiting**: Auth routes (`MODELSHIP_CP_AUTH_RATE_LIMIT_REQUESTS`, default 20/min per client host + path) and mutation routes (`MODELSHIP_CP_WRITE_RATE_LIMIT_REQUESTS`, default 120/min per client host) enforce atomic sliding windows backed by `cp_rate_limit_events` with per-bucket PostgreSQL advisory locks (`pg_advisory_xact_lock(hashtext(bucket_key))`), returning `429 Too Many Requests` when exceeded and failing closed (`503 Service Unavailable`) if the database backend is unreachable.
  - **Proxy Header Policy**: Buckets key off `request.client.host` rather than trusting client-supplied `X-Forwarded-For` headers (preventing trivial IP spoofing, though deployments behind a reverse proxy must configure gateway-level rate limiting so proxy traffic shares do not collide).
- **Payload & CORS Hardening**: Request payload size cap enforced at ASGI middleware before JSON parsing (`413 Payload Too Large`); CORS blocks wildcard `"*"` when `cors_allow_credentials=True`.
