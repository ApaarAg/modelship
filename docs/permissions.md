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

## Separation of Duties (Team Mode)

Promotion (`POST /v1/releases/{id}/promotions`) and rollback authorization (`POST /v1/rollbacks/authorize`) support `policy_mode: "team"` + `require_distinct_approver: true`, ensuring `approved_by` MUST differ from `requested_by` in addition to requiring `confirm: true` and `approver` RBAC privileges.
