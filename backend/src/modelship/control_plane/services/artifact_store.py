"""Path-traversal-safe artifact storage abstraction and metadata indexer."""

import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from modelship.candidate.models import (
    CandidateRecord,
    GateReport,
    QualityDecision,
    VerificationReport,
)
from modelship.control_plane.repositories.metadata_repo import ControlPlaneMetadataRepository
from modelship.exceptions import ControlPlaneError, ResourceNotFoundError
from modelship.hashing import hash_file
from modelship.receipts.store import safe_resolve_under

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def validate_safe_id(value: str, label: str = "identifier") -> str:
    """Validate that an API identifier cannot escape root directories."""
    raw = str(value).strip()
    if not raw or ".." in raw or not _SAFE_ID_RE.match(raw):
        raise ControlPlaneError(
            f"Invalid {label}: '{value}'.",
            details={label: value},
        )
    return raw


def artifact_uri(kind: str, resource_id: str) -> str:
    """Return an opaque logical ``artifact://<kind>/<id>`` reference for HTTP APIs."""
    return f"artifact://{kind}/{resource_id}"


def canonical_model_id(name: str) -> str:
    """Derive a stable, URL-safe ``model_id`` from a model name."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name.strip()).strip("-.")
    return cleaned[:128] if cleaned else "default-model"


class ArtifactStore:
    """Bounded artifact store resolving safe IDs and syncing metadata into PostgreSQL."""

    def __init__(
        self,
        *,
        artifacts_dir: Path,
        metadata_repo: ControlPlaneMetadataRepository,
    ) -> None:
        self.artifacts_dir = Path(artifacts_dir).resolve()
        self.metadata_repo = metadata_repo

    def scrub_paths(self, value: Any) -> Any:
        """Replace configured host artifact directory prefixes with ``artifact://`` URIs."""
        raw_root = str(self.artifacts_dir)
        posix_root = self.artifacts_dir.as_posix()
        prefixes = tuple(dict.fromkeys([raw_root, posix_root]))

        def _walk(item: Any) -> Any:
            if isinstance(item, str):
                out = item
                for pref in prefixes:
                    if pref and pref in out:
                        out = (
                            out.replace(pref + "\\", "artifact://")
                            .replace(pref + "/", "artifact://")
                            .replace(pref, "artifact://")
                        )
                return out.replace("\\", "/") if "artifact://" in out else out
            if isinstance(item, dict):
                return {k: _walk(v) for k, v in item.items()}
            if isinstance(item, list):
                return [_walk(v) for v in item]
            return item

        return _walk(value)

    @property
    def runs_root(self) -> Path:
        return self.artifacts_dir / "runs"

    @property
    def candidates_root(self) -> Path:
        return self.artifacts_dir / "candidates"

    @property
    def releases_root(self) -> Path:
        return self.artifacts_dir / "releases"

    @property
    def exports_root(self) -> Path:
        return self.artifacts_dir / "exports"

    @property
    def packages_root(self) -> Path:
        return self.artifacts_dir / "deployments"

    def resolve_dir(self, root: Path, resource_id: str, label: str) -> Path:
        """Resolve a child artifact directory safely underneath ``root``."""
        safe_id = validate_safe_id(resource_id, label=label)
        root_resolved = root.resolve()
        try:
            target = safe_resolve_under(root_resolved, safe_id)
        except Exception as exc:
            raise ControlPlaneError(
                f"Unsafe {label} path resolution rejected.",
                details={label: resource_id},
            ) from exc
        if not target.is_dir():
            raise ResourceNotFoundError(
                f"{label.replace('_', ' ').capitalize()} '{safe_id}' was not found.",
                details={label: safe_id},
            )
        return target

    def resolve_run_dir(self, run_id: str) -> Path:
        return self.resolve_dir(self.runs_root, run_id, "run_id")

    def resolve_candidate_dir(self, candidate_id: str) -> Path:
        return self.resolve_dir(self.candidates_root, candidate_id, "candidate_id")

    def resolve_release_dir(self, release_id: str) -> Path:
        return self.resolve_dir(self.releases_root, release_id, "release_id")

    def resolve_export_dir(self, export_id: str) -> Path:
        return self.resolve_dir(self.exports_root, export_id, "export_id")

    def resolve_package_dir(self, package_id: str) -> Path:
        return self.resolve_dir(self.packages_root, package_id, "package_id")

    def list_run_artifacts(self, run_id: str) -> list[dict[str, Any]]:
        """List relative artifact descriptors for a training run without exposing host paths."""
        run_dir = self.resolve_run_dir(run_id)
        items: list[dict[str, Any]] = []
        for path in sorted(p for p in run_dir.rglob("*") if not p.is_symlink() and p.is_file()):
            rel_path = path.relative_to(run_dir)
            if any((run_dir / part).is_symlink() for part in rel_path.parents if part != Path(".")):
                continue
            rel = rel_path.as_posix()
            try:
                resolved = safe_resolve_under(run_dir, rel)
            except Exception:
                continue
            if not resolved.is_file():
                continue
            items.append(
                {
                    "relative_path": rel,
                    "artifact_uri": f"artifact://runs/{run_id}/{rel}",
                    "size_bytes": resolved.stat().st_size,
                    "sha256": hash_file(resolved),
                }
            )
        return items

    def sync_runs(self) -> int:
        """Index valid run directories under ``runs/`` into Control Plane PostgreSQL tables."""
        if not self.runs_root.is_dir():
            return 0
        count = 0
        for summary_path in sorted(self.runs_root.glob("*/run_summary.json")):
            try:
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(summary, dict):
                continue
            run_id = str(summary.get("run_id") or summary_path.parent.name)
            experiment_name = str(summary.get("experiment_name") or "default")
            meta_path = summary_path.parent / "model_metadata.json"
            model_meta: dict[str, Any] = {}
            if meta_path.is_file():
                try:
                    loaded_meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    if isinstance(loaded_meta, dict):
                        model_meta = loaded_meta
                except (OSError, json.JSONDecodeError):
                    model_meta = {}

            model_name = str(model_meta.get("name") or summary.get("architecture") or "modelship")
            model_id = canonical_model_id(model_name)
            framework = str(model_meta.get("framework") or "pytorch")
            task = str(model_meta.get("task") or "classification")
            latest_version = str(model_meta.get("model_version") or "0.1.0")
            self.metadata_repo.upsert_model(
                model_id=model_id,
                name=model_name,
                framework=framework,
                task=task,
                latest_version=latest_version,
            )

            eval_val = summary.get("eval_val") or {}
            metrics: dict[str, Any] = {}
            if summary.get("best_val_accuracy") is not None:
                metrics["best_val_accuracy"] = summary.get("best_val_accuracy")
            if summary.get("best_val_loss") is not None:
                metrics["best_val_loss"] = summary.get("best_val_loss")
            if summary.get("best_epoch") is not None:
                metrics["best_epoch"] = summary.get("best_epoch")
            if isinstance(eval_val, dict):
                for k, v in eval_val.items():
                    if isinstance(v, (int, float, str, bool)) or v is None:
                        metrics[f"eval_val_{k}"] = v

            history = summary.get("history")
            if isinstance(history, list):
                metrics["history"] = history

            self.metadata_repo.upsert_run(
                run_id=run_id,
                experiment_name=experiment_name,
                model_id=model_id,
                architecture=str(summary.get("architecture") or "custom"),
                status="COMPLETED",
                mlflow_run_id=summary.get("mlflow_run_id"),
                checkpoint_sha256=summary.get("checkpoint_sha256"),
                artifact_uri=artifact_uri("runs", run_id),
                hyperparameters=dict(summary.get("hyperparameters") or {}),
                metrics=metrics,
                duration_seconds=summary.get("duration_seconds"),
                created_at=summary.get("completed_at") or summary.get("started_at"),
            )
            count += 1
        return count

    def index_candidate_dir(self, candidate_dir: Path) -> dict[str, Any] | None:
        """Index one candidate directory and return the persisted DB record."""
        cand_path = candidate_dir / "candidate.json"
        manifest_path = candidate_dir / "manifest.json"
        if not cand_path.is_file() or not manifest_path.is_file():
            return None
        try:
            record = CandidateRecord.model_validate_json(cand_path.read_text(encoding="utf-8"))
            manifest_raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            return None

        model_info = manifest_raw.get("model") or {}
        model_name = str(model_info.get("name") or record.architecture or "modelship")
        model_id = canonical_model_id(model_name)
        task = str(model_info.get("task") or "classification")
        self.metadata_repo.upsert_model(
            model_id=model_id,
            name=model_name,
            framework=record.framework,
            task=task,
            latest_version=record.model_version,
        )

        ver_payload: dict[str, Any] | None = None
        ver_passed: bool | None = None
        ver_path = candidate_dir / "verification_report.json"
        if ver_path.is_file():
            try:
                ver_report = VerificationReport.model_validate_json(ver_path.read_text("utf-8"))
                ver_passed = ver_report.passed
                ver_payload = self.scrub_paths(ver_report.model_dump(mode="json"))
                ver_payload["candidate_dir"] = artifact_uri("candidates", record.candidate_id)
            except Exception:
                ver_payload = None

        gate_payload: dict[str, Any] | None = None
        gate_decision = "PENDING"
        gate_path = candidate_dir / "gate_report.json"
        dec_path = candidate_dir / "quality_decision.json"
        if gate_path.is_file():
            try:
                gate_report = GateReport.model_validate_json(gate_path.read_text("utf-8"))
                gate_payload = gate_report.model_dump(mode="json")
                gate_decision = str(gate_report.decision)
            except Exception:
                gate_payload = None
        if dec_path.is_file():
            try:
                dec = QualityDecision.model_validate_json(dec_path.read_text("utf-8"))
                gate_decision = str(dec.decision)
                if gate_payload is None:
                    gate_payload = dec.model_dump(mode="json")
                else:
                    gate_payload = {
                        "gate_report": gate_payload,
                        "quality_decision": dec.model_dump(mode="json"),
                    }
            except Exception:
                pass

        sanitized_meta = {
            "candidate": record.model_dump(mode="json"),
            "model": model_info,
            "dataset": manifest_raw.get("dataset") or {},
            "preprocess": manifest_raw.get("preprocess") or {},
        }
        return self.metadata_repo.upsert_candidate(
            candidate_id=record.candidate_id,
            model_id=model_id,
            run_id=record.run_id,
            model_version=record.model_version,
            architecture=record.architecture,
            framework=record.framework,
            checkpoint_sha256=record.checkpoint_sha256,
            manifest_sha256=record.manifest_sha256,
            artifact_uri=artifact_uri("candidates", record.candidate_id),
            verification_passed=ver_passed,
            gate_decision=gate_decision,
            verification_payload=ver_payload,
            gate_report_payload=gate_payload,
            model_metadata_payload=sanitized_meta,
            created_at=record.created_at,
        )

    def sync_candidates(self) -> int:
        self.sync_runs()
        if not self.candidates_root.is_dir():
            return 0
        count = 0
        for cand_dir in sorted(p for p in self.candidates_root.iterdir() if p.is_dir()):
            if self.index_candidate_dir(cand_dir) is not None:
                count += 1
        return count

    def index_release_dir(
        self,
        release_dir: Path,
        *,
        created_by: str | None = None,
        signature_status_override: str | None = None,
    ) -> dict[str, Any] | None:
        release_path = release_dir / "release.json"
        receipt_path = release_dir / "receipt.json"
        if not release_path.is_file() or not receipt_path.is_file():
            return None
        try:
            rel_data = json.loads(release_path.read_text(encoding="utf-8"))
            rec_data = json.loads(receipt_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(rel_data, dict) or not isinstance(rec_data, dict):
            return None

        release_id = str(rel_data.get("release_id") or release_dir.name)
        candidate_id = str(rel_data.get("candidate_id") or rec_data.get("candidate_id") or "")
        model_info = rec_data.get("model_metadata") or rec_data.get("model") or {}
        model_name = str(model_info.get("name") or "modelship")
        model_id = canonical_model_id(model_name)
        self.metadata_repo.upsert_model(
            model_id=model_id,
            name=model_name,
            framework=str(model_info.get("framework") or "pytorch"),
            task=str(model_info.get("task") or "classification"),
            latest_version=str(rel_data.get("release_version") or "0.1.0"),
        )

        # Ensure FK candidate row exists if the candidate directory is present
        cand_dir = self.candidates_root / candidate_id
        if cand_dir.is_dir() and self.metadata_repo.get_candidate(candidate_id) is None:
            self.index_candidate_dir(cand_dir)
        elif self.metadata_repo.get_candidate(candidate_id) is None and candidate_id:
            self.metadata_repo.upsert_candidate(
                candidate_id=candidate_id,
                model_id=model_id,
                run_id=None,
                model_version=str(rel_data.get("release_version") or "0.1.0"),
                architecture=str(rec_data.get("architecture") or "custom"),
                framework=str(model_info.get("framework") or "pytorch"),
                checkpoint_sha256=str(rel_data.get("artifact_sha256") or ""),
                manifest_sha256=str(rec_data.get("candidate_manifest_sha256") or ""),
                artifact_uri=artifact_uri("candidates", candidate_id),
                verification_passed=None,
                gate_decision="PASS",
                model_metadata_payload={"model": model_info},
            )

        sig_path = release_dir / "signature.json"
        signed_key_id: str | None = None
        signature_status: str | None = "UNSIGNED"
        if sig_path.is_file():
            try:
                sig_data = json.loads(sig_path.read_text(encoding="utf-8"))
                signed_key_id = sig_data.get("key_id")
                signature_status = "SIGNED"
            except (OSError, json.JSONDecodeError):
                signature_status = "INVALID_ENVELOPE"

        ver_receipt_path = release_dir / "verification_result.json"
        if ver_receipt_path.is_file():
            try:
                ver_res = json.loads(ver_receipt_path.read_text(encoding="utf-8"))
                if isinstance(ver_res, dict) and "signature_valid" in ver_res:
                    signature_status = "VERIFIED" if ver_res["signature_valid"] else "FAILED"
            except (OSError, json.JSONDecodeError):
                pass

        if signature_status_override is not None:
            signature_status = signature_status_override

        return self.metadata_repo.upsert_release(
            release_id=release_id,
            candidate_id=candidate_id,
            model_id=model_id,
            release_version=str(rel_data.get("release_version") or "0.1.0"),
            status=str(rel_data.get("status") or "CREATED"),
            receipt_sha256=str(rel_data.get("receipt_sha256") or ""),
            artifact_sha256=str(rel_data.get("artifact_sha256") or ""),
            previous_release_id=rel_data.get("previous_release_id"),
            signed_key_id=signed_key_id,
            signature_status=signature_status,
            artifact_uri=artifact_uri("releases", release_id),
            receipt_payload=rec_data,
            created_by=created_by,
            revoked_reason=rel_data.get("revocation_reason"),
            created_at=rel_data.get("created_at"),
        )

    def sync_releases(self) -> int:
        if not self.releases_root.is_dir():
            return 0
        count = 0
        for rel_dir in sorted(p for p in self.releases_root.iterdir() if p.is_dir()):
            if rel_dir.name in ("promotions", "rollbacks", "environments"):
                continue
            if self.index_release_dir(rel_dir) is not None:
                count += 1
        promos_dir = self.releases_root / "promotions"
        if promos_dir.is_dir():
            for p_file in sorted(promos_dir.glob("*.json")):
                self.index_promotion_file(p_file)
        return count

    def index_promotion_file(
        self, promo_path: Path, *, session: Session | None = None
    ) -> dict[str, Any] | None:
        if not promo_path.is_file():
            return None
        try:
            raw_text = promo_path.read_text(encoding="utf-8")
            p_data = json.loads(raw_text)
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(p_data, dict):
            return None
        promo_id = str(p_data.get("promotion_id") or promo_path.stem)
        release_id = str(p_data.get("release_id") or "")
        if not release_id:
            return None
        return self.metadata_repo.upsert_promotion(
            promotion_id=promo_id,
            release_id=release_id,
            target_environment=str(p_data.get("target_environment") or "staging"),
            decision=str(p_data.get("decision") or "APPROVED"),
            reason=str(p_data.get("reason") or ""),
            requested_by=str(p_data.get("requested_by") or "unknown"),
            approved_by=str(p_data.get("approved_by") or "unknown"),
            executed_by=str(p_data.get("executed_by") or "unknown"),
            authorization_sha256=hash_file(promo_path),
            payload=p_data,
            authorized_at=str(p_data.get("authorized_at") or ""),
            session=session,
        )

    def index_export_dir(self, export_dir: Path) -> dict[str, Any] | None:
        rec_path = export_dir / "export_record.json"
        if not rec_path.is_file():
            return None
        try:
            data = json.loads(rec_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        export_id = str(data.get("export_id") or export_dir.name)
        release_id = str(data.get("release_id") or "")
        if not release_id:
            return None
        if self.metadata_repo.get_release(release_id) is None:
            rel_dir = self.releases_root / release_id
            if rel_dir.is_dir():
                self.index_release_dir(rel_dir)
        validation = data.get("validation") or {}
        return self.metadata_repo.upsert_export(
            export_id=export_id,
            release_id=release_id,
            exported_format=str(data.get("exported_format") or "onnx"),
            exported_sha256=str(data.get("exported_sha256") or ""),
            validation_status=str(validation.get("status") or "UNKNOWN"),
            max_abs_error=validation.get("max_abs_error"),
            artifact_uri=artifact_uri("exports", export_id),
            record_payload=data,
            exported_at=str(data.get("exported_at") or ""),
        )

    def sync_exports(self) -> int:
        if not self.exports_root.is_dir():
            return 0
        count = 0
        for exp_dir in sorted(p for p in self.exports_root.iterdir() if p.is_dir()):
            if self.index_export_dir(exp_dir) is not None:
                count += 1
        return count

    def index_package_dir(self, pkg_dir: Path) -> dict[str, Any] | None:
        manifest_path = pkg_dir / "manifest.json"
        if not manifest_path.is_file():
            return None
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        pkg_id = str(data.get("package_id") or pkg_dir.name)
        release_id = str(data.get("release_id") or "")
        export_id = str(data.get("export_id") or "")
        promotion_id = str(data.get("promotion_id") or "")
        if not (release_id and export_id and promotion_id):
            return None
        return self.metadata_repo.upsert_package(
            package_id=pkg_id,
            release_id=release_id,
            export_id=export_id,
            promotion_id=promotion_id,
            environment=str(data.get("environment") or "staging"),
            model_sha256=str(data.get("model_sha256") or ""),
            manifest_sha256=hash_file(manifest_path),
            artifact_uri=artifact_uri("deployments", pkg_id),
            manifest_payload=data,
            created_at=str(data.get("created_at") or ""),
        )

    def sync_packages(self) -> int:
        if not self.packages_root.is_dir():
            return 0
        count = 0
        for pkg_dir in sorted(p for p in self.packages_root.iterdir() if p.is_dir()):
            if self.index_package_dir(pkg_dir) is not None:
                count += 1
        return count

    def sync_all(self) -> dict[str, int]:
        """Synchronize runs, candidates, releases, exports, and packages into PostgreSQL."""
        return {
            "runs": self.sync_runs(),
            "candidates": self.sync_candidates(),
            "releases": self.sync_releases(),
            "exports": self.sync_exports(),
            "packages": self.sync_packages(),
        }
