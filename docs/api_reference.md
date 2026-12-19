# ModelShip Control Plane API Reference

All Control Plane endpoints live under the standalone FastAPI application (`modelship.control_plane.app:app`, OpenAPI schema at `/openapi.json` and Swagger UI at `/docs`).

- **Standard Pagination Query Params**: `limit` (`1..100`, default `20`), `offset` (`>= 0`), `sort_order` (`asc` | `desc`).
- **Standard Error Schema**: `{ "request_id": "cpreq_...", "error_code": "...", "message": "..." }` with `X-Request-ID` response header.

## Endpoint Inventory (67 Routes)

| Endpoint | Method | Request | Response | Permission | Purpose |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `/health/live` | `GET` | — | `HealthStatusResponse` | Public | Control Plane process liveness probe |
| `/health/ready` | `GET` | — | `ReadinessResponse` | Public | Checks PostgreSQL connectivity & Alembic `0003` tables (`200` or `503`) |
| `/v1/control-plane/info` | `GET` | — | `ControlPlaneInfoResponse` | Public | Version, environment, and supported RBAC roles |
| `/v1/auth/login` | `POST` | `LoginRequest` | `TokenResponse` | Public (rate-limited) | Verify password via Scrypt and issue HS256 JWT + refresh token |
| `/v1/auth/refresh` | `POST` | `RefreshRequest` | `TokenResponse` | Public (rate-limited) | Atomically rotate revocable refresh session |
| `/v1/auth/logout` | `POST` | — (Bearer JWT) | `LogoutResponse` | Authenticated | Revoke session (`sid`) immediately invalidating access JWT |
| `/v1/auth/me` | `GET` | — | `UserPublicResponse` | Authenticated | Inspect current user profile and RBAC role |
| `/v1/auth/users` | `POST` | `CreateUserRequest` | `UserPublicResponse` (`201`) | `users:manage` (`approver`) | Provision new Control Plane user account |
| `/v1/experiments` | `GET` | Pagination params | `PaginatedResponse[ExperimentSummaryItem]` | `experiments:read` | List experiments summarized from runs |
| `/v1/experiments/{experiment_id}` | `GET` | — | `ExperimentDetailResponse` | `experiments:read` | Inspect experiment metadata and recent runs |
| `/v1/experiments/{experiment_id}/runs` | `GET` | Filters + pagination | `PaginatedResponse[ExperimentRunItem]` | `experiments:read` | Filter and paginate runs inside an experiment |
| `/v1/runs` | `GET` | Filters + pagination | `PaginatedResponse[ExperimentRunItem]` | `experiments:read` | Query training runs across experiments |
| `/v1/runs/{run_id}` | `GET` | — | `ExperimentRunItem` | `experiments:read` | Inspect single training run summary |
| `/v1/runs/{run_id}/metrics` | `GET` | — | `RunMetricsResponse` | `experiments:read` | Read hyperparameters and logged metrics for a run |
| `/v1/runs/{run_id}/artifacts` | `GET` | — | `RunArtifactsResponse` | `experiments:read` | List bounded `artifact://` references & SHA-256 checksums |
| `/v1/models` | `GET` | Filters + pagination | `PaginatedResponse[ModelItem]` | `models:read` | Browse registered models by task/framework |
| `/v1/models/{model_id}` | `GET` | — | `ModelDetailResponse` | `models:read` | Inspect model metadata and recent runs |
| `/v1/candidates` | `GET` | Filters + pagination | `PaginatedResponse[CandidateItem]` | `candidates:read` | List candidates and gate decisions |
| `/v1/candidates` | `POST` | `CreateCandidateRequest` | `CandidateItem` (`201`) | `candidates:create` | Package and register immutable candidate from `run_id` |
| `/v1/candidates/{candidate_id}` | `GET` | — | `CandidateItem` | `candidates:read` | Inspect candidate metadata and digests |
| `/v1/candidates/{candidate_id}/verification` | `GET` | — | `CandidateVerificationResponse` | `candidates:read` | Read structured candidate artifact verification report |
| `/v1/candidates/{candidate_id}/gate-report` | `GET` | — | `CandidateGateReportResponse` | `candidates:read` | Read independent quality gate report & decision |
| `/v1/candidates/{candidate_id}/evaluate` | `POST` | `EvaluateGateRequest` | `JobResponse` (`202`) | `candidates:evaluate` | Execute independent quality gates asynchronously or inline |
| `/v1/jobs` | `GET` | Filter (`resource_id`, `status`) | `list[JobResponse]` | `candidates:read` | List Control Plane background jobs |
| `/v1/jobs/{job_id}` | `GET` | — | `JobResponse` | `candidates:read` | Poll background job state (`QUEUED`/`RUNNING`/`SUCCEEDED`/`FAILED`) |
| `/v1/releases` | `GET` | Filters + pagination | `PaginatedResponse[ReleaseItem]` | `releases:read` | List immutable model releases |
| `/v1/releases` | `POST` | `CreateReleaseRequest` | `ReleaseItem` (`201`) | `releases:create` | Mint immutable release & canonical receipt from passing candidate |
| `/v1/releases/{release_id}` | `GET` | — | `ReleaseItem` | `releases:read` | Inspect release status, signature status, and metadata |
| `/v1/releases/{release_id}/receipt` | `GET` | — | `ReleaseReceiptResponse` | `releases:read` | Retrieve immutable canonical receipt and SHA-256 digest |
| `/v1/releases/{release_id}/verification` | `GET` | — | `ReleaseVerificationResponse` | `releases:read` | Inspect release cryptographic verification against `TrustPolicy` |
| `/v1/releases/{release_id}/sign` | `POST` | `SignReleaseRequest` | `SignatureEnvelopeResponse` | `releases:sign` (`approver`) | Sign release receipt with server Ed25519 key (private key never exposed) |
| `/v1/releases/{release_id}/verify` | `POST` | — | `ReleaseVerificationResponse` | `releases:verify` | Verify release receipt & transition `CREATED -> VERIFIED` |
| `/v1/releases/{release_id}/promotion-requests` | `POST` | `CreateApprovalRequest` | `ApprovalRequestItem` (`201`) | `releases:request` | Create server-attributed promotion approval request |
| `/v1/releases/{release_id}/promotions` | `POST` | `PromoteReleaseRequest` | `PromotionItem` (`201`) | `releases:promote` (`approver`) | Authorize promotion to environment (`staging`/`production`) enforcing server SoD |
| `/v1/releases/{release_id}/revoke` | `POST` | `RevokeReleaseRequest` | `ReleaseItem` | `releases:revoke` (`approver`) | Permanently mark release `REVOKED` blocking deploy/rollback |
| `/v1/promotions` | `GET` | Filters + pagination | `PaginatedResponse[PromotionItem]` | `releases:read` | List promotion authorizations |
| `/v1/promotions/{promotion_id}` | `GET` | — | `PromotionItem` | `releases:read` | Inspect single promotion authorization |
| `/v1/exports` | `GET` | `release_id` + pagination | `PaginatedResponse[ExportItem]` | `exports:read` | List ONNX export records and numerical parity results |
| `/v1/exports` | `POST` | `CreateExportRequest` | `ExportItem` (`201`) | `exports:create` | Export verified PyTorch release to validated ONNX artifact |
| `/v1/exports/{export_id}` | `GET` | — | `ExportItem` | `exports:read` | Inspect single ONNX export record |
| `/v1/packages` | `GET` | Filters + pagination | `PaginatedResponse[PackageItem]` | `packages:read` | List self-contained deployment bundles |
| `/v1/packages` | `POST` | `CreatePackageRequest` | `PackageItem` (`201`) | `packages:create` | Package verified ONNX export, promotion, and receipts |
| `/v1/packages/{package_id}` | `GET` | — | `PackageItem` | `packages:read` | Inspect deployment package metadata & digests |
| `/v1/packages/{package_id}/verify` | `POST` | — | `PackageVerificationResponse` | `packages:create` | Run PyTorch-free cryptographic package verification |
| `/v1/deployments` | `GET` | Filters + pagination | `PaginatedResponse[DeploymentItem]` | `deployments:read` | List environment deployments |
| `/v1/deployments` | `POST` | `CreateDeploymentRequest` | `DeploymentItem` (`201`) | `deployments:manage` | Verify package and start serving runtime (`ACTIVE`) |
| `/v1/deployments/active` | `GET` | `?environment=staging` | `DeploymentItem` | `deployments:read` | Return currently `ACTIVE` deployment for target environment |
| `/v1/deployments/{deployment_id}` | `GET` | — | `DeploymentItem` | `deployments:read` | Inspect deployment record & runtime status |
| `/v1/deployments/{deployment_id}/stop` | `POST` | — | `DeploymentStopResponse` | `deployments:manage` | Stop serving runtime and mark active record `SUPERSEDED` |
| `/v1/predictions` | `GET` | Filters + pagination | `PaginatedResponse[PredictionItem]` | `predictions:read` | Paginate prediction telemetry metadata (no raw tensors) |
| `/v1/predictions/{prediction_id}` | `GET` | — | `PredictionItem` | `predictions:read` | Inspect single prediction metadata record |
| `/v1/monitoring/status` | `GET` | `?deployment_id=&environment=` | `MonitoringStatusResponse` | `monitoring:read` | Unified health, metrics, drift, performance & alert overview |
| `/v1/monitoring/snapshots` | `GET` | `deployment_id` + pagination | `PaginatedResponse[Snapshot]` | `monitoring:read` | List persisted telemetry snapshots |
| `/v1/monitoring/drift` | `GET` | `deployment_id`, `scope` + pagination | `PaginatedResponse[DriftEval]` | `monitoring:read` | List historical input and prediction drift checks |
| `/v1/monitoring/performance` | `GET` | `deployment_id` + pagination | `PaginatedResponse[PerfEval]` | `monitoring:read` | List ground-truth performance evaluations |
| `/v1/monitoring/alerts` | `GET` | Filters + pagination | `PaginatedResponse[AlertRecord]` | `alerts:read` | List OPEN/RESOLVED alerts with severity & explanation |
| `/v1/monitoring/alerts/{alert_id}` | `GET` | — | `AlertRecord` | `alerts:read` | Inspect single alert record |
| `/v1/monitoring/labels` | `POST` | `IngestLabelsRequest` | `IngestLabelsResponse` | `monitoring:labels:write` | Attach validated delayed ground-truth labels to predictions |
| `/v1/monitoring/drift/evaluate` | `POST` | `EvaluateDriftRequest` | `EvaluateDriftResponse` | `monitoring:evaluate` | Compute & persist input/prediction drift and trigger alerts |
| `/v1/monitoring/performance/evaluate` | `POST` | `EvaluatePerformanceRequest` | `EvaluatePerformanceResponse` | `monitoring:evaluate` | Evaluate delayed ground-truth metrics and trigger alerts |
| `/v1/monitoring/alerts/{alert_id}/resolve` | `POST` | `ResolveAlertRequest` | `AlertRecord` | `alerts:resolve` | Resolve an open alert with operator note |
| `/v1/rollbacks` | `GET` | Filters + pagination | `PaginatedResponse[RollbackItem]` | `rollbacks:read` | List rollback authorizations & execution outcomes |
| `/v1/rollbacks/requests` | `POST` | `CreateApprovalRequest` | `ApprovalRequestItem` (`201`) | `rollbacks:request` | Create server-attributed rollback approval request |
| `/v1/rollbacks/authorize` | `POST` | `AuthorizeRollbackRequest` | `RollbackItem` (`201`) | `rollbacks:authorize` (`approver`) | Authorize rollback to verified release (`NOT_EXECUTED`) enforcing server SoD |
| `/v1/rollbacks/{rollback_id}/execute` | `POST` | `ExecuteRollbackRequest` | `RollbackItem` | `rollbacks:execute` (`approver`) | Execute verified single-in-flight safe environment rollback |
| `/v1/rollbacks/{rollback_id}` | `GET` | — | `RollbackItem` | `rollbacks:read` | Inspect rollback authorization & execution record |
| `/v1/audit-logs` | `GET` | Filters + pagination | `PaginatedResponse[AuditLogItem]` | `audit:read` (`approver`) | Query tamper-evident Control Plane security & action audit trail |
