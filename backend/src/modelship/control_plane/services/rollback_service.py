"""Safe transactional rollback authorization and execution engine."""

import contextlib
import hashlib
import json
import socket
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from modelship.control_plane.pagination import (
    PaginatedResponse,
    PaginationParams,
    build_paginated_response,
)
from modelship.control_plane.repositories.approval_repo import ApprovalRequestRepository
from modelship.control_plane.repositories.metadata_repo import ControlPlaneMetadataRepository
from modelship.control_plane.repositories.rollback_repo import RollbackRepository
from modelship.control_plane.schemas.rollbacks import (
    AuthorizeRollbackRequest,
    CreateRollbackRequestBody,
    ExecuteRollbackRequest,
)
from modelship.control_plane.services.artifact_store import ArtifactStore, validate_safe_id
from modelship.control_plane.services.audit_service import AuditService
from modelship.control_plane.services.deployment_service import (
    LocalRuntimeController,
    RuntimeController,
)
from modelship.deploy.models import DeploymentRecord
from modelship.deploy.package import verify_deployment_package
from modelship.deploy.repository import DeploymentRepository
from modelship.exceptions import (
    AuthorizationError,
    ConflictError,
    DeploymentPackageError,
    ReleaseError,
    ResourceNotFoundError,
)
from modelship.receipts.authorization import authorize_rollback
from modelship.receipts.lifecycle import _persist_release_record, load_release
from modelship.receipts.models import AuthorizationPolicy, RollbackAuthorization, TrustPolicy
from modelship.receipts.signing import load_trust_policy
from modelship.receipts.store import atomic_write_text, exclusive_file_lock
from modelship.receipts.verification import verify_release_receipt


def _port_is_in_use(host: str, port: int) -> bool:
    bind_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((bind_host, port))
            return False
        except OSError:
            return True


def _allocate_free_port(host: str, *, avoid_port: int | None = None) -> int:
    bind_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    for _ in range(8):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((bind_host, 0))
            candidate = int(sock.getsockname()[1])
            if candidate != avoid_port:
                return candidate
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((bind_host, 0))
        return int(sock.getsockname()[1])


def _resolve_handoff_port(
    *,
    host: str,
    requested_port: int,
    prev_active: DeploymentRecord | None,
    mode: str,
) -> int:
    if mode != "local-uvicorn":
        return requested_port
    prev_port: int | None = None
    if prev_active is not None:
        raw_port = (prev_active.deployment_metadata or {}).get("port")
        if isinstance(raw_port, int):
            prev_port = raw_port
    if prev_port == requested_port or _port_is_in_use(host, requested_port):
        return _allocate_free_port(host, avoid_port=requested_port)
    return requested_port


class RollbackService:
    """Safely authorizes and executes environment rollbacks with strict verification."""

    def __init__(
        self,
        *,
        rollback_repo: RollbackRepository,
        metadata_repo: ControlPlaneMetadataRepository,
        deployment_repo: DeploymentRepository,
        artifact_store: ArtifactStore,
        audit_service: AuditService,
        database_url: str,
        keys_dir: Path,
        trust_policy_path: Path,
        rollback_lock: threading.Lock,
        runtime_controller: RuntimeController | None = None,
        approval_repo: ApprovalRequestRepository | None = None,
        authorization_policy: AuthorizationPolicy | None = None,
        approval_ttl_seconds: int = 86400,
    ) -> None:
        self._repo = rollback_repo
        self._meta = metadata_repo
        self._deploy_repo = deployment_repo
        self._store = artifact_store
        self._audit = audit_service
        self._db_url = database_url
        self._keys_dir = Path(keys_dir)
        self._trust_policy_path = Path(trust_policy_path)
        self._lock = rollback_lock
        self._runtime: RuntimeController = runtime_controller or LocalRuntimeController()
        self._approval_repo = approval_repo
        self._auth_policy = authorization_policy or AuthorizationPolicy(
            mode="team",
            require_distinct_approver=True,
        )
        self._approval_ttl_seconds = max(60, int(approval_ttl_seconds))

    def _authoritative_active_override(
        self, environment: str
    ) -> tuple[str | None, str | None] | None:
        active_dep = self._deploy_repo.get_active_deployment(environment)
        if active_dep is not None:
            return active_dep.release_id, active_dep.promotion_id
        if self._deploy_repo.list_deployments(environment=environment):
            return None, None
        return None

    def _active_trust_policy(self) -> TrustPolicy:
        return load_trust_policy(trust_policy_path=self._trust_policy_path)

    def _sync_rollbacks_from_disk(self) -> None:
        rb_root = self._store.releases_root / "rollbacks"
        if not rb_root.is_dir():
            return
        for rb_file in sorted(rb_root.glob("*.json")):
            try:
                raw_bytes = rb_file.read_bytes()
                rb_obj = RollbackAuthorization.model_validate_json(raw_bytes.decode("utf-8"))
                sha = hashlib.sha256(raw_bytes).hexdigest()
                self._repo.create_authorization_record(
                    rollback_id=rb_obj.rollback_id,
                    target_environment=rb_obj.target_environment,
                    current_active_release_id=rb_obj.current_active_release_id,
                    target_release_id=rb_obj.target_release_id,
                    requested_by=rb_obj.requested_by,
                    approved_by=rb_obj.approved_by,
                    reason=rb_obj.reason,
                    authorization_sha256=sha,
                    payload=rb_obj.model_dump(mode="json"),
                    authorized_at=rb_obj.authorized_at,
                )
            except Exception:
                continue

    def list_rollbacks(
        self,
        *,
        environment: str | None = None,
        execution_status: str | None = None,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        self._sync_rollbacks_from_disk()
        rows, total = self._repo.list_rollbacks(
            environment=environment,
            execution_status=execution_status,
            limit=pagination.limit,
            offset=pagination.offset,
        )
        return build_paginated_response(
            items=rows,
            limit=pagination.limit,
            offset=pagination.offset,
            total=total,
        )

    def get_rollback(self, rollback_id: str) -> dict[str, Any]:
        safe_id = validate_safe_id(rollback_id, label="rollback_id")
        self._sync_rollbacks_from_disk()
        row = self._repo.get_rollback(safe_id)
        if row is None:
            raise ResourceNotFoundError(
                f"Rollback '{safe_id}' was not found.",
                details={"rollback_id": safe_id},
            )
        return row

    def request_rollback(
        self,
        payload: CreateRollbackRequestBody,
        *,
        actor_id: str,
        actor_username: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        if self._approval_repo is None:
            raise AuthorizationError("Approval request repository is unavailable.")
        safe_target_id = validate_safe_id(payload.target_release_id, label="target_release_id")
        rel_dir = self._store.resolve_release_dir(safe_target_id)
        if self._meta.get_release(rel_dir.name) is None:
            self._store.index_release_dir(rel_dir)
        row = self._approval_repo.create_request(
            action_type="ROLLBACK",
            target_release_id=rel_dir.name,
            target_environment=payload.target_environment,
            requested_by_user_id=actor_id,
            requested_by_username=actor_username,
            reason=payload.reason,
            ttl_seconds=self._approval_ttl_seconds,
        )
        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="rollback.request",
            resource_type="approval_request",
            resource_id=str(row["request_id"]),
            outcome="SUCCESS",
            request_id=request_id,
            reason=payload.reason,
            details={
                "target_release_id": rel_dir.name,
                "environment": payload.target_environment,
                "requested_by": actor_username,
            },
        )
        return row

    def list_rollback_requests(
        self,
        *,
        status: str | None = None,
        target_release_id: str | None = None,
        environment: str | None = None,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        if self._approval_repo is None:
            return build_paginated_response(
                items=[], limit=pagination.limit, offset=pagination.offset, total=0
            )
        rows, total = self._approval_repo.list_requests(
            action_type="ROLLBACK",
            status=status,
            target_release_id=target_release_id,
            target_environment=environment,
            limit=pagination.limit,
            offset=pagination.offset,
            sort_order=pagination.sort_order,
        )
        return build_paginated_response(
            items=rows,
            limit=pagination.limit,
            offset=pagination.offset,
            total=total,
        )

    def authorize_rollback(
        self,
        payload: AuthorizeRollbackRequest,
        *,
        actor_id: str,
        actor_username: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        safe_target_id = validate_safe_id(payload.target_release_id, label="target_release_id")
        policy = self._auth_policy
        enforce_distinct = policy.mode == "team" and policy.require_distinct_approver

        approval_req: dict[str, Any] | None = None
        if payload.approval_request_id is not None:
            if self._approval_repo is None:
                raise AuthorizationError("Approval request repository is unavailable.")
            safe_apr_id = validate_safe_id(payload.approval_request_id, label="approval_request_id")
            approval_req = self._approval_repo.validate_request_for_approval(
                safe_apr_id,
                action_type="ROLLBACK",
                target_release_id=safe_target_id,
                target_environment=payload.target_environment,
                approver_user_id=actor_id,
                approver_username=actor_username,
                require_distinct_actor=enforce_distinct,
            )
            requested_by = str(approval_req["requested_by_username"])
        elif enforce_distinct:
            raise AuthorizationError(
                "Team separation-of-duties requires an approval_request_id created by a distinct "
                "authenticated requester.",
                details={
                    "target_release_id": safe_target_id,
                    "environment": payload.target_environment,
                },
            )
        else:
            requested_by = actor_username

        approved_by = actor_username
        rb_obj = authorize_rollback(
            safe_target_id,
            target_environment=payload.target_environment,
            reason=payload.reason,
            requested_by=requested_by,
            approved_by=approved_by,
            executed_by=actor_username,
            confirm=payload.confirm,
            policy=policy,
            output_dir=self._store.releases_root,
            keys_dir=self._keys_dir,
            trust_policy=self._active_trust_policy(),
            active_release_override=self._authoritative_active_override(payload.target_environment),
        )
        rb_file = self._store.releases_root / "rollbacks" / f"{rb_obj.rollback_id}.json"
        try:
            sha = hashlib.sha256(rb_file.read_bytes()).hexdigest()
            with self._repo._session_factory() as session, session.begin():
                if approval_req is not None and self._approval_repo is not None:
                    self._approval_repo.mark_consumed(
                        str(approval_req["request_id"]),
                        consumed_resource_id=rb_obj.rollback_id,
                        session=session,
                    )
                row = self._repo.create_authorization_record(
                    rollback_id=rb_obj.rollback_id,
                    target_environment=rb_obj.target_environment,
                    current_active_release_id=rb_obj.current_active_release_id,
                    target_release_id=rb_obj.target_release_id,
                    requested_by=rb_obj.requested_by,
                    approved_by=rb_obj.approved_by,
                    reason=rb_obj.reason,
                    authorization_sha256=sha,
                    payload=rb_obj.model_dump(mode="json"),
                    authorized_at=rb_obj.authorized_at,
                    session=session,
                )
        except Exception:
            rb_file.unlink(missing_ok=True)
            rb_file.with_suffix(".sha256").unlink(missing_ok=True)
            raise
        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="rollback.authorize",
            resource_type="rollback",
            resource_id=rb_obj.rollback_id,
            outcome="SUCCESS",
            request_id=request_id,
            reason=payload.reason,
            details={
                "target_release_id": rb_obj.target_release_id,
                "environment": rb_obj.target_environment,
                "previous_active_release_id": rb_obj.current_active_release_id,
                "policy_mode": policy.mode,
                "require_distinct_approver": policy.require_distinct_approver,
                "requested_by": requested_by,
                "approved_by": approved_by,
                "approval_request_id": (
                    str(approval_req["request_id"]) if approval_req is not None else None
                ),
            },
        )
        return row

    def _verify_authorization_file(self, rollback_id: str, expected_sha256: str) -> None:
        rb_file = self._store.releases_root / "rollbacks" / f"{rollback_id}.json"
        if not rb_file.is_file():
            raise AuthorizationError(
                f"Rollback authorization artifact missing on disk for '{rollback_id}'.",
                details={"rollback_id": rollback_id},
            )
        actual_sha = hashlib.sha256(rb_file.read_bytes()).hexdigest()
        if actual_sha != expected_sha256:
            raise AuthorizationError(
                f"Rollback authorization receipt tampered for '{rollback_id}'.",
                details={"rollback_id": rollback_id},
            )
        sha_sidecar = self._store.releases_root / "rollbacks" / f"{rollback_id}.sha256"
        if sha_sidecar.is_file():
            recorded = sha_sidecar.read_text(encoding="utf-8").strip().split()[0]
            if recorded != actual_sha:
                raise AuthorizationError(
                    f"Rollback authorization digest file mismatch for '{rollback_id}'.",
                    details={"rollback_id": rollback_id},
                )

    def _resolve_target_package_dir(
        self,
        *,
        target_release_id: str,
        environment: str,
        explicit_package_id: str | None,
    ) -> Path:
        if explicit_package_id is not None:
            return self._store.resolve_package_dir(explicit_package_id)

        self._store.sync_packages()
        pkgs, _ = self._meta.list_packages(
            release_id=target_release_id,
            environment=environment,
            limit=20,
            offset=0,
        )
        if not pkgs:
            raise DeploymentPackageError(
                f"No deployment package found for release '{target_release_id}' "
                f"in environment '{environment}'.",
                details={"release_id": target_release_id, "environment": environment},
            )
        return self._store.resolve_package_dir(str(pkgs[0]["package_id"]))

    def _update_environment_release_state(
        self,
        *,
        target_release_id: str,
        environment: str,
        rollback_id: str,
    ) -> None:
        root = self._store.releases_root
        with exclusive_file_lock(root / ".releases.lock"):
            now = datetime.now(tz=UTC).isoformat()
            env_file = root / "environments" / f"{environment}.json"
            prev_active_id: str | None = None
            if env_file.is_file():
                try:
                    env_data = json.loads(env_file.read_text(encoding="utf-8"))
                    prev_active_id = env_data.get("active_release_id")
                except (OSError, json.JSONDecodeError):
                    prev_active_id = None

            if prev_active_id and prev_active_id != target_release_id:
                with contextlib.suppress(ReleaseError):
                    prev_rec = load_release(prev_active_id, output_dir=root)
                    if prev_rec.status == "ACTIVE":
                        _persist_release_record(
                            root / prev_rec.release_id,
                            prev_rec.model_copy(update={"status": "SUPERSEDED", "updated_at": now}),
                        )

            target_rec = load_release(target_release_id, output_dir=root)
            activated = target_rec.model_copy(update={"status": "ACTIVE", "updated_at": now})
            _persist_release_record(root / activated.release_id, activated)
            atomic_write_text(
                env_file,
                json.dumps(
                    {
                        "environment": environment,
                        "active_release_id": activated.release_id,
                        "release_version": activated.release_version,
                        "receipt_sha256": activated.receipt_sha256,
                        "previous_active_release_id": prev_active_id,
                        "promotion_id": None,
                        "rollback_id": rollback_id,
                        "updated_at": now,
                    },
                    indent=2,
                    sort_keys=True,
                ),
            )
        self._store.sync_releases()

    def execute_rollback(
        self,
        rollback_id: str,
        payload: ExecuteRollbackRequest,
        *,
        actor_id: str,
        actor_username: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        if not payload.confirm:
            raise AuthorizationError(
                "Explicit confirmation (confirm=True) is required to execute rollback."
            )

        safe_rb_id = validate_safe_id(rollback_id, label="rollback_id")
        self._sync_rollbacks_from_disk()
        existing = self._repo.get_rollback(safe_rb_id)
        if existing is None:
            raise ResourceNotFoundError(
                f"Rollback authorization '{safe_rb_id}' was not found.",
                details={"rollback_id": safe_rb_id},
            )

        with self._lock:
            claimed = self._repo.claim_execution(safe_rb_id, executed_by=actor_username)
            if claimed is None:
                raise ResourceNotFoundError(
                    f"Rollback authorization '{safe_rb_id}' was not found.",
                    details={"rollback_id": safe_rb_id},
                )

            env = str(claimed["target_environment"])
            target_rel_id = str(claimed["target_release_id"])
            prev_active = self._deploy_repo.get_active_deployment(env)
            prev_dep_id = prev_active.deployment_id if prev_active is not None else None

            started_new_dep_id: str | None = None
            try:
                # 1. Verify authorization receipt integrity against stored SHA-256
                self._verify_authorization_file(
                    safe_rb_id,
                    str(claimed["authorization_sha256"]),
                )

                # 2. Re-verify target release has not been revoked and passes TrustPolicy
                target_rec = load_release(target_rel_id, output_dir=self._store.releases_root)
                if target_rec.status == "REVOKED":
                    raise AuthorizationError(
                        f"Cannot roll back to revoked release '{target_rel_id}'.",
                        details={"target_release_id": target_rel_id},
                    )
                if target_rec.status == "CREATED":
                    raise AuthorizationError(
                        f"Cannot roll back to unverified release '{target_rel_id}'.",
                        details={"target_release_id": target_rel_id},
                    )

                policy = self._active_trust_policy()
                ver_res = verify_release_receipt(
                    target_rel_id,
                    output_dir=self._store.releases_root,
                    keys_dir=self._keys_dir,
                    trust_policy=policy,
                )
                if ver_res.status != "VALID":
                    raise AuthorizationError(
                        f"Target release '{target_rel_id}' failed receipt verification "
                        f"({ver_res.status}); rollback aborted.",
                        details={"target_release_id": target_rel_id, "status": ver_res.status},
                    )

                # 3. Resolve & cryptographically verify target deployment package
                pkg_dir = self._resolve_target_package_dir(
                    target_release_id=target_rel_id,
                    environment=env,
                    explicit_package_id=payload.package_id,
                )
                manifest = verify_deployment_package(
                    pkg_dir,
                    keys_dir=self._keys_dir,
                    trust_policy=policy,
                )
                if manifest.release_id != target_rel_id or manifest.environment != env:
                    raise ConflictError(
                        f"Deployment package '{manifest.package_id}' does not match "
                        f"target release '{target_rel_id}' for '{env}'.",
                        details={"package_id": manifest.package_id},
                    )

                # 4. Activate target runtime on a non-colliding handoff port while previous
                # stays live; stop previous runtime only after readiness & DB activation.
                handoff_port = _resolve_handoff_port(
                    host=payload.host,
                    requested_port=payload.port,
                    prev_active=prev_active,
                    mode=payload.mode,
                )
                new_dep_id = f"dep-rb-{uuid.uuid4().hex[:10]}"
                new_dep = self._runtime.start(
                    package_dir=pkg_dir,
                    environment=env,
                    deployment_id=new_dep_id,
                    database_url=self._db_url,
                    mode=payload.mode,
                    host=payload.host,
                    port=handoff_port,
                    persistence_mode=payload.persistence_mode,
                    keys_dir=self._keys_dir,
                    trust_policy=policy,
                    trust_policy_path=self._trust_policy_path,
                    require_signature=policy.require_signature,
                )
                started_new_dep_id = new_dep.deployment_id

                # 5. Synchronize active release pointer, then stop superseded local runtime process.
                # In docker-compose singleton 'api' mode, up -d api already replaced the container.
                self._update_environment_release_state(
                    target_release_id=target_rel_id,
                    environment=env,
                    rollback_id=safe_rb_id,
                )
                if (
                    payload.mode == "local-uvicorn"
                    and prev_dep_id
                    and prev_dep_id != new_dep.deployment_id
                ):
                    with contextlib.suppress(Exception):
                        self._runtime.stop(prev_dep_id)

                completed = self._repo.complete_execution(
                    safe_rb_id,
                    succeeded=True,
                    previous_deployment_id=prev_dep_id,
                    executed_deployment_id=new_dep.deployment_id,
                )
                self._audit.record(
                    actor_id=actor_id,
                    actor_role=actor_role,
                    action="rollback.execute",
                    resource_type="rollback",
                    resource_id=safe_rb_id,
                    outcome="SUCCESS",
                    request_id=request_id,
                    details={
                        "target_release_id": target_rel_id,
                        "environment": env,
                        "previous_deployment_id": prev_dep_id,
                        "executed_deployment_id": new_dep.deployment_id,
                        "requested_port": payload.port,
                        "handoff_port": handoff_port,
                    },
                )
                return completed
            except Exception as exc:
                if started_new_dep_id is not None and payload.mode == "local-uvicorn":
                    with contextlib.suppress(Exception):
                        self._runtime.stop(started_new_dep_id)
                with contextlib.suppress(Exception):
                    self._repo.complete_execution(
                        safe_rb_id,
                        succeeded=False,
                        previous_deployment_id=prev_dep_id,
                        executed_deployment_id=None,
                        error_message=str(exc),
                    )
                with contextlib.suppress(Exception):
                    self._audit.record(
                        actor_id=actor_id,
                        actor_role=actor_role,
                        action="rollback.execute",
                        resource_type="rollback",
                        resource_id=safe_rb_id,
                        outcome="FAILED",
                        request_id=request_id,
                        reason=str(exc),
                        details={"target_release_id": target_rel_id, "environment": env},
                    )
                raise
