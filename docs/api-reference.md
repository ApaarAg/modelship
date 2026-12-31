# ModelShip API Reference Overview

ModelShip exposes two independent FastAPI applications:

1. **Control Plane API** (`modelship.control_plane.app:app`, default port `8001`): **64 OpenAPI path entries** covering authentication, RBAC, experiments, candidates, releases, promotions, exports, deployments, monitoring, rollbacks, durable jobs, and audit logs.
2. **Inference Serving API** (`modelship.serve.app:app`, default port `8000`): Lightweight, PyTorch-free ONNX Runtime endpoints.

For the complete route-by-route Control Plane table (methods, schemas, and required RBAC permissions), see [Control Plane API Reference](api_reference.md).

---

## Control Plane Endpoint Groups (`/v1/*` & Health)

| Group | Prefix | Auth / Permission |
| :--- | :--- | :--- |
| **Health & Info** | `/health/live`, `/health/ready`, `/v1/control-plane/info` | Public |
| **Authentication** | `/v1/auth/login`, `/refresh`, `/logout`, `/me`, `/users` | Rate-limited public login/refresh; `users:manage` for user creation |
| **Experiments & Models** | `/v1/experiments*`, `/v1/runs*`, `/v1/models*` | `experiments:read`, `models:read` |
| **Candidates & Jobs** | `/v1/candidates*`, `/v1/jobs*` | `candidates:read` / `create` / `evaluate` |
| **Releases & Promotions** | `/v1/releases*`, `/v1/promotion-requests`, `/v1/promotions*` | `releases:read` / `create` / `verify` / `sign` / `promote` / `revoke` |
| **Exports & Packages** | `/v1/exports*`, `/v1/packages*` | `exports:*`, `packages:*` |
| **Deployments & Predictions** | `/v1/deployments*`, `/v1/predictions*` | `deployments:read` / `manage`, `predictions:read` |
| **Monitoring & Alerts** | `/v1/monitoring/*`, `/v1/alerts*` | `monitoring:*`, `alerts:*` |
| **Rollbacks** | `/v1/rollbacks*` | `rollbacks:read` / `authorize` / `execute` |
| **Audit Trail** | `/v1/audit-logs` | `audit:read` (`approver` only) |

## Serving API Endpoints (`:8000`)

| Endpoint | Method | Purpose |
| :--- | :--- | :--- |
| `/health/live` | `GET` | Process liveness |
| `/health/ready` | `GET` | Runtime + package + optional DB readiness |
| `/v1/model` | `GET` | Loaded package metadata & labels |
| `/v1/predict` | `POST` | Batched ONNX Runtime inference |
| `/metrics` | `GET` | Prometheus metrics (Bearer token guarded when `MODELSHIP_SERVE_MONITORING_AUTH_TOKEN` is set) |
