# Frontend Integration Guide (React + TypeScript)

The ModelShip Control Plane is designed so a **React + TypeScript** frontend operates exclusively through documented `/v1/...` HTTP endpoints — never accessing local filesystems, MLflow SQLite, PostgreSQL directly, or internal SDK modules.

## Environment & CORS Configuration

Point your Vite/React app to the Control Plane base URL:

```env
VITE_CONTROL_PLANE_URL=http://127.0.0.1:8001
```

In `.env` on the Control Plane server, whitelist your frontend origin explicitly:

```env
MODELSHIP_CP_CORS_ORIGINS=["http://localhost:5173"]
MODELSHIP_CP_CORS_ALLOW_CREDENTIALS=true
```

## Authentication & Token Refresh Flow

```ts
// 1. Login
const res = await fetch(`${BASE_URL}/v1/auth/login`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ username, password }),
});
const { access_token, refresh_token, expires_in, user } = await res.json();

// 2. Attach Bearer header on API requests
const authHeaders = { Authorization: `Bearer ${access_token}` };

// 3. On 401 Unauthorized, rotate once using refresh_token via /v1/auth/refresh
//    On 403 Forbidden, display insufficient RBAC permissions notice
```

## Pagination Convention

All list endpoints return a consistent pagination envelope:

```json
{
  "items": [...],
  "pagination": {
    "limit": 20,
    "offset": 0,
    "total": 42,
    "has_more": true
  }
}
```

Query parameters supported across list routes: `limit` (1..100), `offset` (>= 0), `sort_order` (`asc` | `desc`).

## Long-Running Quality Gate Polling (`202 Accepted`)

Triggering `POST /v1/candidates/{candidate_id}/evaluate` returns `202 Accepted` with a `JobResponse`:

```ts
const job = await post(`/v1/candidates/${id}/evaluate`, { async_mode: true, ... });
// Poll GET /v1/jobs/{job.job_id} until status is "SUCCEEDED" or "FAILED"
```

## Standard Error Format

All `4xx`/`5xx` errors return a uniform JSON schema paired with an `X-Request-ID` header:

```json
{
  "request_id": "cpreq_...",
  "error_code": "permission_denied",
  "message": "Human-readable actionable explanation"
}
```

Handle `401` (re-authenticate/refresh), `403` (missing role permission), `404` (resource missing), `409` (conflict/replay/in-flight lock), `422` (validation/domain gate failure), and `429` (rate limited).

## Primary UI Views Mapped to Control Plane Endpoints

| UI Page | Control Plane Endpoints |
| :--- | :--- |
| **Login / Profile** | `POST /v1/auth/login`, `POST /v1/auth/refresh`, `POST /v1/auth/logout`, `GET /v1/auth/me` |
| **Experiments & Runs** | `GET /v1/experiments`, `GET /v1/experiments/{id}/runs`, `GET /v1/runs/{id}/metrics`, `GET /v1/runs/{id}/artifacts` |
| **Models Catalog** | `GET /v1/models`, `GET /v1/models/{id}` |
| **Candidates & Gates** | `GET/POST /v1/candidates`, `GET /v1/candidates/{id}/verification`, `POST /v1/candidates/{id}/evaluate`, `GET /v1/jobs/{job_id}`, `GET /v1/candidates/{id}/gate-report` |
| **Releases & Promotions** | `GET/POST /v1/releases`, `GET /v1/releases/{id}/receipt`, `POST /v1/releases/{id}/{sign,verify,promotion-requests,promotions,revoke}`, `GET /v1/promotions` |
| **ONNX Exports & Packages** | `GET/POST /v1/exports`, `GET/POST /v1/packages`, `POST /v1/packages/{id}/verify` |
| **Deployments & Predictions** | `GET/POST /v1/deployments`, `GET /v1/deployments/active`, `POST /v1/deployments/{id}/stop`, `GET /v1/predictions` |
| **Monitoring & Alerts** | `GET /v1/monitoring/{status,snapshots,drift,performance,alerts}`, `POST /v1/monitoring/{labels,drift/evaluate,performance/evaluate,alerts/{id}/resolve}` |
| **Safe Rollbacks** | `GET /v1/rollbacks`, `POST /v1/rollbacks/requests`, `POST /v1/rollbacks/authorize`, `POST /v1/rollbacks/{id}/execute` |
| **Governance & Audit** | `GET /v1/audit-logs`, `POST /v1/auth/users` |
