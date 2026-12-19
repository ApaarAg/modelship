"""Release, signing, verification, promotion, export, and deployment package orchestration."""

from pathlib import Path
from typing import Any

from modelship.control_plane.pagination import (
    PaginatedResponse,
    PaginationParams,
    build_paginated_response,
)
from modelship.control_plane.repositories.approval_repo import ApprovalRequestRepository
from modelship.control_plane.repositories.metadata_repo import ControlPlaneMetadataRepository
from modelship.control_plane.schemas.releases import (
    CreateExportRequest,
    CreatePackageRequest,
    CreatePromotionRequestBody,
    CreateReleaseRequest,
    PromoteReleaseRequest,
    RevokeReleaseRequest,
    SignReleaseRequest,
)
from modelship.control_plane.services.artifact_store import (
    ArtifactStore,
    validate_safe_id,
)
from modelship.control_plane.services.audit_service import AuditService
from modelship.deploy.exporter import ONNXExporter
from modelship.deploy.package import create_deployment_package, verify_deployment_package
from modelship.deploy.repository import DeploymentRepository
from modelship.exceptions import AuthorizationError, ConflictError, ResourceNotFoundError
from modelship.receipts.authorization import authorize_promotion
from modelship.receipts.lifecycle import (
    create_release,
    load_release,
    load_release_receipt,
    revoke_release,
    verify_release,
)
from modelship.receipts.models import AuthorizationPolicy, TrustPolicy
from modelship.receipts.signing import load_trust_policy, sign_receipt
from modelship.receipts.verification import verify_release_receipt


class ReleaseService:
    """Orchestrates immutable releases, signing, promotion, ONNX export, and packages."""

    def __init__(
        self,
        *,
        metadata_repo: ControlPlaneMetadataRepository,
        artifact_store: ArtifactStore,
        audit_service: AuditService,
        keys_dir: Path,
        trust_policy_path: Path,
        deployment_repo: DeploymentRepository | None = None,
        approval_repo: ApprovalRequestRepository | None = None,
        authorization_policy: AuthorizationPolicy | None = None,
        approval_ttl_seconds: int = 86400,
    ) -> None:
        self._repo = metadata_repo
        self._store = artifact_store
        self._audit = audit_service
        self._keys_dir = Path(keys_dir)
        self._trust_policy_path = Path(trust_policy_path)
        self._deploy_repo = deployment_repo
        self._approval_repo = approval_repo
        self._auth_policy = authorization_policy or AuthorizationPolicy(
            mode="team",
            require_distinct_approver=True,
        )
        self._approval_ttl_seconds = max(60, int(approval_ttl_seconds))

    def _authoritative_active_override(
        self, environment: str
    ) -> tuple[str | None, str | None] | None:
        if self._deploy_repo is None:
            return None
        active_dep = self._deploy_repo.get_active_deployment(environment)
        if active_dep is not None:
            return active_dep.release_id, active_dep.promotion_id
        if self._deploy_repo.list_deployments(environment=environment):
            return None, None
        return None

    def _active_trust_policy(self) -> TrustPolicy:
        return load_trust_policy(trust_policy_path=self._trust_policy_path)

    def list_releases(
        self,
        *,
        status: str | None = None,
        model_id: str | None = None,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        self._store.sync_releases()
        rows, total = self._repo.list_releases(
            status=status,
            model_id=model_id,
            sort_order=pagination.sort_order,
            limit=pagination.limit,
            offset=pagination.offset,
        )
        return build_paginated_response(
            items=rows,
            limit=pagination.limit,
            offset=pagination.offset,
            total=total,
        )

    def get_release(self, release_id: str) -> dict[str, Any]:
        safe_id = validate_safe_id(release_id, label="release_id")
        self._store.sync_releases()
        row = self._repo.get_release(safe_id)
        if row is None:
            raise ResourceNotFoundError(
                f"Release '{safe_id}' was not found.",
                details={"release_id": safe_id},
            )
        return row

    def create_release(
        self,
        payload: CreateReleaseRequest,
        *,
        actor_id: str,
        actor_username: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        cand_dir = self._store.resolve_candidate_dir(payload.candidate_id)
        safe_rel_id = (
            validate_safe_id(payload.release_id, label="release_id")
            if payload.release_id is not None
            else None
        )
        if safe_rel_id and (self._store.releases_root / safe_rel_id).exists():
            raise ConflictError(
                f"Release '{safe_rel_id}' already exists.",
                details={"release_id": safe_rel_id},
            )
        prev_id = (
            validate_safe_id(payload.previous_release_id, label="previous_release_id")
            if payload.previous_release_id is not None
            else None
        )
        record = create_release(
            cand_dir,
            release_version=payload.release_version,
            release_id=safe_rel_id,
            output_dir=self._store.releases_root,
            previous_release_id=prev_id,
        )
        rel_dir = self._store.resolve_release_dir(record.release_id)
        row = self._store.index_release_dir(rel_dir, created_by=actor_username)
        if row is None:
            raise ResourceNotFoundError("Release created but could not be indexed.")

        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="release.create",
            resource_type="release",
            resource_id=record.release_id,
            outcome="SUCCESS",
            request_id=request_id,
            details={"candidate_id": record.candidate_id, "receipt_sha256": record.receipt_sha256},
        )
        return row

    def get_receipt(self, release_id: str) -> dict[str, Any]:
        row = self.get_release(release_id)
        receipt = load_release_receipt(row["release_id"], output_dir=self._store.releases_root)
        return {
            "release_id": row["release_id"],
            "receipt_sha256": row["receipt_sha256"],
            "artifact_uri": row["artifact_uri"],
            "receipt": receipt.model_dump(mode="json"),
        }

    def sign_release(
        self,
        release_id: str,
        payload: SignReleaseRequest,
        *,
        actor_id: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        rel_dir = self._store.resolve_release_dir(release_id)
        safe_key_id = validate_safe_id(payload.key_id, label="key_id")
        envelope = sign_receipt(
            rel_dir.name,
            key_id=safe_key_id,
            keys_dir=self._keys_dir,
            output_dir=self._store.releases_root,
            signer_mode=payload.signer_mode,
            trust_policy_path=self._trust_policy_path,
        )
        self._store.index_release_dir(rel_dir, signature_status_override="SIGNED")
        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="release.sign",
            resource_type="release",
            resource_id=rel_dir.name,
            outcome="SUCCESS",
            request_id=request_id,
            details={"key_id": envelope.key_id, "receipt_sha256": envelope.receipt_sha256},
        )
        return {
            "release_id": rel_dir.name,
            **envelope.model_dump(mode="json"),
        }

    def get_verification(self, release_id: str) -> dict[str, Any]:
        rel_dir = self._store.resolve_release_dir(release_id)
        record = load_release(rel_dir.name, output_dir=self._store.releases_root)
        result = verify_release_receipt(
            rel_dir.name,
            output_dir=self._store.releases_root,
            keys_dir=self._keys_dir,
            trust_policy=self._active_trust_policy(),
        )
        return {
            "release_id": rel_dir.name,
            "release_status": record.status,
            "verification": self._store.scrub_paths(result.model_dump(mode="json")),
        }

    def verify_release(
        self,
        release_id: str,
        *,
        actor_id: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        rel_dir = self._store.resolve_release_dir(release_id)
        record, result = verify_release(
            rel_dir.name,
            output_dir=self._store.releases_root,
            keys_dir=self._keys_dir,
            trust_policy=self._active_trust_policy(),
        )
        sig_status = None
        if result.signature_valid is True:
            sig_status = "VERIFIED_TRUSTED" if result.signature_trusted else "VERIFIED_UNTRUSTED"
        elif result.signature_valid is False:
            sig_status = "INVALID"
        self._store.index_release_dir(rel_dir, signature_status_override=sig_status)

        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="release.verify",
            resource_type="release",
            resource_id=rel_dir.name,
            outcome="SUCCESS" if result.status == "VALID" else "FAILED",
            request_id=request_id,
            details={"verification_status": result.status, "release_status": record.status},
        )
        return {
            "release_id": rel_dir.name,
            "release_status": record.status,
            "verification": self._store.scrub_paths(result.model_dump(mode="json")),
        }

    def request_promotion(
        self,
        release_id: str,
        payload: CreatePromotionRequestBody,
        *,
        actor_id: str,
        actor_username: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        if self._approval_repo is None:
            raise AuthorizationError("Approval request repository is unavailable.")
        rel_dir = self._store.resolve_release_dir(release_id)
        if self._repo.get_release(rel_dir.name) is None:
            self._store.index_release_dir(rel_dir)
        row = self._approval_repo.create_request(
            action_type="PROMOTION",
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
            action="release.promotion_request",
            resource_type="approval_request",
            resource_id=str(row["request_id"]),
            outcome="SUCCESS",
            request_id=request_id,
            reason=payload.reason,
            details={
                "release_id": rel_dir.name,
                "environment": payload.target_environment,
                "requested_by": actor_username,
            },
        )
        return row

    def list_promotion_requests(
        self,
        *,
        status: str | None = None,
        release_id: str | None = None,
        environment: str | None = None,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        if self._approval_repo is None:
            return build_paginated_response(
                items=[], limit=pagination.limit, offset=pagination.offset, total=0
            )
        rows, total = self._approval_repo.list_requests(
            action_type="PROMOTION",
            status=status,
            target_release_id=release_id,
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

    def promote_release(
        self,
        release_id: str,
        payload: PromoteReleaseRequest,
        *,
        actor_id: str,
        actor_username: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        rel_dir = self._store.resolve_release_dir(release_id)
        policy = self._auth_policy
        enforce_distinct = policy.mode == "team" and policy.require_distinct_approver

        approval_req: dict[str, Any] | None = None
        if payload.approval_request_id is not None:
            if self._approval_repo is None:
                raise AuthorizationError("Approval request repository is unavailable.")
            safe_apr_id = validate_safe_id(payload.approval_request_id, label="approval_request_id")
            approval_req = self._approval_repo.validate_request_for_approval(
                safe_apr_id,
                action_type="PROMOTION",
                target_release_id=rel_dir.name,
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
                    "release_id": rel_dir.name,
                    "environment": payload.target_environment,
                },
            )
        else:
            requested_by = actor_username

        approved_by = actor_username
        env_file = self._store.releases_root / "environments" / f"{payload.target_environment}.json"
        rel_json = rel_dir / "release.json"
        prev_env_bytes = (
            env_file.read_bytes() if (payload.activate and env_file.is_file()) else None
        )
        prev_rel_bytes = (
            rel_json.read_bytes() if (payload.activate and rel_json.is_file()) else None
        )

        auth_obj = authorize_promotion(
            rel_dir.name,
            target_environment=payload.target_environment,
            reason=payload.reason,
            requested_by=requested_by,
            approved_by=approved_by,
            executed_by=actor_username,
            confirm=payload.confirm,
            policy=policy,
            activate=payload.activate,
            output_dir=self._store.releases_root,
            keys_dir=self._keys_dir,
            trust_policy=self._active_trust_policy(),
            active_release_override=self._authoritative_active_override(payload.target_environment),
        )
        promo_file = self._store.releases_root / "promotions" / f"{auth_obj.promotion_id}.json"
        try:
            self._store.index_release_dir(rel_dir)
            with self._store.metadata_repo._session_factory() as session, session.begin():
                if approval_req is not None and self._approval_repo is not None:
                    self._approval_repo.mark_consumed(
                        str(approval_req["request_id"]),
                        consumed_resource_id=auth_obj.promotion_id,
                        session=session,
                    )
                promo_row = self._store.index_promotion_file(promo_file, session=session)
                if promo_row is None:
                    raise ResourceNotFoundError("Promotion authorized but could not be indexed.")
        except Exception:
            promo_file.unlink(missing_ok=True)
            promo_file.with_suffix(".sha256").unlink(missing_ok=True)
            if payload.activate:
                if prev_env_bytes is None:
                    env_file.unlink(missing_ok=True)
                else:
                    env_file.write_bytes(prev_env_bytes)
                if prev_rel_bytes is not None:
                    rel_json.write_bytes(prev_rel_bytes)
            raise

        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="release.promote",
            resource_type="promotion",
            resource_id=auth_obj.promotion_id,
            outcome="SUCCESS",
            request_id=request_id,
            reason=payload.reason,
            details={
                "release_id": rel_dir.name,
                "environment": payload.target_environment,
                "activate": payload.activate,
                "policy_mode": policy.mode,
                "require_distinct_approver": policy.require_distinct_approver,
                "requested_by": requested_by,
                "approved_by": approved_by,
                "approval_request_id": (
                    str(approval_req["request_id"]) if approval_req is not None else None
                ),
            },
        )
        return promo_row

    def revoke_release(
        self,
        release_id: str,
        payload: RevokeReleaseRequest,
        *,
        actor_id: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        rel_dir = self._store.resolve_release_dir(release_id)
        record = revoke_release(
            rel_dir.name,
            reason=payload.reason,
            output_dir=self._store.releases_root,
        )
        row = self._store.index_release_dir(rel_dir)
        if row is None:
            raise ResourceNotFoundError(f"Release '{record.release_id}' could not be indexed.")

        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="release.revoke",
            resource_type="release",
            resource_id=rel_dir.name,
            outcome="SUCCESS",
            request_id=request_id,
            reason=payload.reason,
        )
        return row

    def list_promotions(
        self,
        *,
        release_id: str | None = None,
        environment: str | None = None,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        self._store.sync_releases()
        rows, total = self._repo.list_promotions(
            release_id=release_id,
            environment=environment,
            limit=pagination.limit,
            offset=pagination.offset,
        )
        return build_paginated_response(
            items=rows,
            limit=pagination.limit,
            offset=pagination.offset,
            total=total,
        )

    def get_promotion(self, promotion_id: str) -> dict[str, Any]:
        safe_id = validate_safe_id(promotion_id, label="promotion_id")
        self._store.sync_releases()
        row = self._repo.get_promotion(safe_id)
        if row is None:
            raise ResourceNotFoundError(
                f"Promotion '{safe_id}' was not found.",
                details={"promotion_id": safe_id},
            )
        return row

    def list_exports(
        self,
        *,
        release_id: str | None = None,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        self._store.sync_exports()
        rows, total = self._repo.list_exports(
            release_id=release_id,
            limit=pagination.limit,
            offset=pagination.offset,
        )
        return build_paginated_response(
            items=rows,
            limit=pagination.limit,
            offset=pagination.offset,
            total=total,
        )

    def get_export(self, export_id: str) -> dict[str, Any]:
        safe_id = validate_safe_id(export_id, label="export_id")
        self._store.sync_exports()
        row = self._repo.get_export(safe_id)
        if row is None:
            raise ResourceNotFoundError(
                f"Export '{safe_id}' was not found.",
                details={"export_id": safe_id},
            )
        return row

    def create_export(
        self,
        payload: CreateExportRequest,
        *,
        actor_id: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        rel_dir = self._store.resolve_release_dir(payload.release_id)
        safe_exp_id = (
            validate_safe_id(payload.export_id, label="export_id")
            if payload.export_id is not None
            else None
        )
        if safe_exp_id and (self._store.exports_root / safe_exp_id).exists():
            raise ConflictError(
                f"Export '{safe_exp_id}' already exists.",
                details={"export_id": safe_exp_id},
            )
        exp = ONNXExporter().export(
            rel_dir.name,
            output_dir=self._store.exports_root,
            releases_dir=self._store.releases_root,
            keys_dir=self._keys_dir,
            trust_policy=self._active_trust_policy(),
            export_id=safe_exp_id,
            opset_version=payload.opset_version,
            atol=payload.atol,
            rtol=payload.rtol,
        )
        exp_dir = self._store.resolve_export_dir(exp.export_id)
        row = self._store.index_export_dir(exp_dir)
        if row is None:
            raise ResourceNotFoundError("Export completed but could not be indexed.")

        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="export.create",
            resource_type="export",
            resource_id=exp.export_id,
            outcome="SUCCESS",
            request_id=request_id,
            details={"release_id": exp.release_id, "sha256": exp.exported_sha256},
        )
        return row

    def list_packages(
        self,
        *,
        release_id: str | None = None,
        environment: str | None = None,
        pagination: PaginationParams,
    ) -> PaginatedResponse[dict[str, Any]]:
        self._store.sync_packages()
        rows, total = self._repo.list_packages(
            release_id=release_id,
            environment=environment,
            limit=pagination.limit,
            offset=pagination.offset,
        )
        return build_paginated_response(
            items=rows,
            limit=pagination.limit,
            offset=pagination.offset,
            total=total,
        )

    def get_package(self, package_id: str) -> dict[str, Any]:
        safe_id = validate_safe_id(package_id, label="package_id")
        self._store.sync_packages()
        row = self._repo.get_package(safe_id)
        if row is None:
            raise ResourceNotFoundError(
                f"Deployment package '{safe_id}' was not found.",
                details={"package_id": safe_id},
            )
        return row

    def create_package(
        self,
        payload: CreatePackageRequest,
        *,
        actor_id: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        rel_dir = self._store.resolve_release_dir(payload.release_id)
        safe_exp_id = (
            validate_safe_id(payload.export_id, label="export_id")
            if payload.export_id is not None
            else None
        )
        safe_promo_id = (
            validate_safe_id(payload.promotion_id, label="promotion_id")
            if payload.promotion_id is not None
            else None
        )
        safe_pkg_id = (
            validate_safe_id(payload.package_id, label="package_id")
            if payload.package_id is not None
            else None
        )
        pkg_dir, manifest = create_deployment_package(
            rel_dir.name,
            environment=payload.environment,
            export_id=safe_exp_id,
            promotion_id=safe_promo_id,
            package_id=safe_pkg_id,
            output_dir=self._store.packages_root,
            releases_dir=self._store.releases_root,
            exports_dir=self._store.exports_root,
            keys_dir=self._keys_dir,
            trust_policy=self._active_trust_policy(),
        )
        row = self._store.index_package_dir(pkg_dir)
        if row is None:
            raise ResourceNotFoundError("Deployment package created but could not be indexed.")

        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="package.create",
            resource_type="package",
            resource_id=manifest.package_id,
            outcome="SUCCESS",
            request_id=request_id,
            details={"release_id": manifest.release_id, "environment": manifest.environment},
        )
        return row

    def verify_package(
        self,
        package_id: str,
        *,
        actor_id: str,
        actor_role: str,
        request_id: str,
    ) -> dict[str, Any]:
        pkg_dir = self._store.resolve_package_dir(package_id)
        manifest = verify_deployment_package(
            pkg_dir,
            keys_dir=self._keys_dir,
            trust_policy=self._active_trust_policy(),
        )
        row = self._store.index_package_dir(pkg_dir)
        self._audit.record(
            actor_id=actor_id,
            actor_role=actor_role,
            action="package.verify",
            resource_type="package",
            resource_id=manifest.package_id,
            outcome="SUCCESS",
            request_id=request_id,
        )
        return {
            "package_id": manifest.package_id,
            "verified": True,
            "environment": manifest.environment,
            "release_id": manifest.release_id,
            "model_sha256": manifest.model_sha256,
            "artifact_uri": (
                row["artifact_uri"] if row else f"artifact://deployments/{manifest.package_id}"
            ),
        }
