# RBAC Permissions & Governance Matrix

ModelShip enforces fine-grained permissions across three built-in roles (`viewer`, `operator`, `approver`). Every denied authorization check (`403 Forbidden`) and privileged mutation is durably written to `cp_audit_logs` with `request_id` and structured JSON context.

## Role Hierarchy

| Role | Scope | Summary |
| :--- | :--- | :--- |
| **`viewer`** | Read-only telemetry & metadata | Can inspect experiments, runs, models, candidates, releases, receipts, verification status, exports, packages, deployments, predictions, monitoring snapshots, drift, performance, alerts, and rollback history. Cannot mutate any resource. |
| **`operator`** | Standard ML & SRE operations | All `viewer` permissions, plus: create candidates, trigger gate evaluations, create/verify releases, export ONNX artifacts, build/verify deployment packages, deploy/stop serving runtimes, ingest delayed labels, run drift/performance evaluations, and resolve monitoring alerts. |
| **`approver`** | Governance, security & production change | All `operator` permissions, plus: sign releases (`releases:sign`), promote releases (`releases:promote`), revoke releases (`releases:revoke`), authorize rollbacks (`rollbacks:authorize`), execute rollbacks (`rollbacks:execute`), inspect audit logs (`audit:read`), and manage users (`users:manage`). |

## Complete Permission Mapping

| Permission | `viewer` | `operator` | `approver` |
| :--- | :---: | :---: | :---: |
| `experiments:read`, `models:read`, `candidates:read` | Yes | Yes | Yes |
| `releases:read`, `exports:read`, `packages:read` | Yes | Yes | Yes |
| `deployments:read`, `predictions:read` | Yes | Yes | Yes |
| `monitoring:read`, `alerts:read`, `rollbacks:read` | Yes | Yes | Yes |
| `candidates:create`, `candidates:evaluate` | No | Yes | Yes |
| `releases:create`, `releases:verify` | No | Yes | Yes |
| `exports:create`, `packages:create`, `deployments:manage` | No | Yes | Yes |
| `monitoring:labels:write`, `monitoring:evaluate`, `alerts:resolve` | No | Yes | Yes |
| `releases:sign`, `releases:promote`, `releases:revoke` | No | No | Yes |
| `rollbacks:authorize`, `rollbacks:execute` | No | No | Yes |
| `audit:read`, `users:manage` | No | No | Yes |

## Separation of Duties (Server-Controlled Policy)

Separation-of-duties policy is configured strictly on the server via `MODELSHIP_CP_AUTHORIZATION_POLICY_MODE` (`team` default, or `solo`) and `MODELSHIP_CP_REQUIRE_DISTINCT_APPROVER` (`true` default). Callers cannot supply `requested_by`, `approved_by`, `policy_mode`, or `require_distinct_approver` in HTTP request payloads (`extra="forbid"` rejects spoofed fields with `422`).

In `team` mode, approvals follow an authenticated two-step single-use request flow:
1. An authenticated `operator` or `approver` creates a request via `POST /v1/releases/{id}/promotion-requests` or `POST /v1/rollbacks/requests` (server binds `requested_by` to the JWT actor).
2. An authenticated `approver` confirms via `POST /v1/releases/{id}/promotions` or `POST /v1/rollbacks/authorize` with `request_id` and `confirm: true` (server enforces `approved_by != requested_by` and consumes the request atomically).
