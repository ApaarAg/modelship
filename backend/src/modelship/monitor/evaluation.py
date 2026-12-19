"""Delayed ground-truth label ingestion, validation, and model performance evaluation."""

import math
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from modelship.exceptions import MonitoringError
from modelship.monitor.adapters import (
    MonitoringAdapterRegistry,
    PerformanceEvaluationAdapter,
    build_default_registry,
)
from modelship.monitor.models import (
    GroundTruthLabelInput,
    GroundTruthLabelRecord,
    PerformanceEvaluationResult,
)
from modelship.monitor.repository import (
    MonitoringRepository,
    ensure_monitoring_tables,
    resolve_monitoring_database_url,
)


def validate_and_normalize_label(
    raw_label: Any,
    *,
    task: str,
    class_labels: Sequence[str] | None = None,
) -> int | float | str | list[int] | list[float]:
    """Validate and normalize one delayed ground-truth label against ``task``."""
    norm_task = task.strip().lower()
    if "multilabel" in norm_task or "multi_label" in norm_task:
        if (
            not isinstance(raw_label, list)
            or not raw_label
            or any(isinstance(v, bool) for v in raw_label)
        ):
            raise MonitoringError(
                "Multilabel task requires a non-empty binary integer list label, "
                f"got {raw_label!r}."
            )
        normalized: list[int] = []
        for item in raw_label:
            if not isinstance(item, int) or item not in (0, 1):
                raise MonitoringError(f"Multilabel vector entries must be 0 or 1, got {item!r}.")
            normalized.append(item)
        if (
            class_labels is not None
            and len(class_labels) > 0
            and len(normalized) != len(class_labels)
        ):
            raise MonitoringError(
                f"Multilabel vector length {len(normalized)} disagrees with expected "
                f"{len(class_labels)} labels."
            )
        return normalized

    if "regress" in norm_task:
        if isinstance(raw_label, Sequence) and not isinstance(raw_label, (str, bytes, bytearray)):
            if not raw_label:
                raise MonitoringError("Regression target vector cannot be empty.")
            vec: list[float] = []
            for entry in raw_label:
                if isinstance(entry, bool):
                    raise MonitoringError("Regression target vector entries cannot be boolean.")
                try:
                    num = float(entry)
                except (TypeError, ValueError) as exc:
                    raise MonitoringError(
                        f"Invalid numeric entry in regression target vector: {entry!r}"
                    ) from exc
                if not math.isfinite(num):
                    raise MonitoringError(
                        f"Regression target vector entries must be finite, got {entry!r}."
                    )
                vec.append(num)
            return vec
        if isinstance(raw_label, bool):
            raise MonitoringError("Regression target cannot be boolean.")
        try:
            val = float(raw_label)
        except (TypeError, ValueError) as exc:
            raise MonitoringError(f"Invalid numeric regression target: {raw_label!r}") from exc
        if not math.isfinite(val):
            raise MonitoringError(f"Regression target must be finite, got {raw_label!r}.")
        return val

    # Classification or custom discrete label
    if isinstance(raw_label, bool):
        raise MonitoringError("Classification label cannot be boolean.")
    if isinstance(raw_label, int):
        if raw_label < 0:
            raise MonitoringError(f"Class index label must be >= 0, got {raw_label}.")
        if class_labels is not None and len(class_labels) > 0:
            if raw_label >= len(class_labels):
                raise MonitoringError(
                    f"Class index {raw_label} exceeds class_labels count {len(class_labels)}."
                )
            return str(class_labels[raw_label])
        return raw_label

    if isinstance(raw_label, str):
        cleaned = raw_label.strip()
        if not cleaned:
            raise MonitoringError("Classification label cannot be empty.")
        if class_labels is not None and len(class_labels) > 0 and cleaned not in class_labels:
            raise MonitoringError(
                f"Label {cleaned!r} is not in declared model class_labels ({list(class_labels)}).",
                details={"label": cleaned},
            )
        return cleaned

    raise MonitoringError(f"Unsupported classification label type: {type(raw_label).__name__}.")


def ingest_ground_truth_labels(
    labels: Sequence[GroundTruthLabelInput],
    *,
    database_url: str | None = None,
    skip_duplicates: bool = False,
    validate_against_deployment: bool = True,
) -> list[GroundTruthLabelRecord]:
    """Validate and atomically attach delayed ground-truth labels to recorded predictions."""
    if not labels:
        raise MonitoringError("At least one ground-truth label must be supplied.")

    db_url = resolve_monitoring_database_url(database_url)
    ensure_monitoring_tables(db_url)

    mon_repo = MonitoringRepository(db_url)
    try:
        normalized_inputs = list(labels)
        if validate_against_deployment:
            from sqlalchemy import select

            from modelship.deploy.db import PredictionORM
            from modelship.monitor.db import GroundTruthLabelORM, PredictionOutcomeORM

            cache_dep: dict[str, dict[str, Any]] = {}
            validated: list[GroundTruthLabelInput] = []
            seen_pairs: set[tuple[str, int]] = set()
            with mon_repo.session_factory() as session:
                for item in normalized_inputs:
                    pred_row = session.get(PredictionORM, item.prediction_id)
                    if pred_row is None:
                        raise MonitoringError(
                            f"Unknown prediction_id '{item.prediction_id}'; cannot attach label.",
                            details={"prediction_id": item.prediction_id},
                        )
                    if item.sample_index >= pred_row.batch_size:
                        raise MonitoringError(
                            f"sample_index={item.sample_index} exceeds recorded prediction "
                            f"batch_size={pred_row.batch_size} for '{item.prediction_id}'.",
                            details={
                                "prediction_id": item.prediction_id,
                                "batch_size": pred_row.batch_size,
                            },
                        )

                    pair = (item.prediction_id, item.sample_index)
                    if skip_duplicates:
                        if pair in seen_pairs:
                            continue
                        dup = session.scalars(
                            select(GroundTruthLabelORM).where(
                                GroundTruthLabelORM.prediction_id == item.prediction_id,
                                GroundTruthLabelORM.sample_index == item.sample_index,
                            )
                        ).first()
                        if dup is not None:
                            seen_pairs.add(pair)
                            continue
                    seen_pairs.add(pair)

                    if pred_row.deployment_id not in cache_dep:
                        dep_rec = mon_repo.get_deployment(pred_row.deployment_id)
                        cache_dep[pred_row.deployment_id] = (
                            dict(dep_rec.deployment_metadata) if dep_rec is not None else {}
                        )
                    meta = cache_dep[pred_row.deployment_id]

                    outcome_row = session.get(
                        PredictionOutcomeORM, (item.prediction_id, item.sample_index)
                    )
                    task_name = (
                        outcome_row.task
                        if outcome_row is not None
                        else str(meta.get("task", "classification"))
                    )
                    raw_classes = meta.get("class_labels")
                    cls_list = (
                        [str(c) for c in raw_classes] if isinstance(raw_classes, list) else None
                    )
                    norm_label = validate_and_normalize_label(
                        item.true_label,
                        task=task_name,
                        class_labels=cls_list,
                    )
                    validated.append(item.model_copy(update={"true_label": norm_label}))
            if skip_duplicates and not validated:
                return []
            normalized_inputs = validated

        return mon_repo.add_ground_truth_labels(
            normalized_inputs,
            skip_duplicates=skip_duplicates,
        )
    finally:
        mon_repo.close()


def evaluate_pairs_direct(
    y_true: Sequence[Any],
    y_pred: Sequence[Any],
    *,
    task: str,
    deployment_id: str = "offline",
    release_id: str = "unknown",
    min_samples: int = 10,
    class_labels: Sequence[str] | None = None,
    evaluation_adapter: PerformanceEvaluationAdapter | None = None,
    registry: MonitoringAdapterRegistry | None = None,
) -> PerformanceEvaluationResult:
    """Evaluate matched target/prediction sequences without database dependencies."""
    now_iso = datetime.now(tz=UTC).isoformat()
    eval_id = f"perf_{uuid.uuid4().hex[:14]}"
    if len(y_true) != len(y_pred):
        return PerformanceEvaluationResult(
            perf_eval_id=eval_id,
            deployment_id=deployment_id,
            release_id=release_id,
            task=task,
            status="INVALID",
            labeled_count=len(y_true),
            matched_prediction_count=len(y_pred),
            invalid_count=abs(len(y_true) - len(y_pred)),
            min_samples_required=min_samples,
            warnings=["Mismatched target and prediction sample counts."],
            evaluated_at=now_iso,
            message="Evaluation invalid: y_true and y_pred lengths disagree.",
        )

    n = len(y_true)
    if n == 0 or n < min_samples:
        return PerformanceEvaluationResult(
            perf_eval_id=eval_id,
            deployment_id=deployment_id,
            release_id=release_id,
            task=task,
            status="INSUFFICIENT_DATA",
            labeled_count=n,
            matched_prediction_count=n,
            min_samples_required=min_samples,
            warnings=[f"Only {n} matched sample(s); need at least {min_samples}."],
            evaluated_at=now_iso,
            message=f"Insufficient labeled samples ({n} < {min_samples}) for task '{task}'.",
        )

    reg = registry or build_default_registry()
    adapter = evaluation_adapter or reg.resolve_evaluation_adapter(task)
    try:
        metrics, warnings = adapter.evaluate(y_true, y_pred, class_labels=class_labels)
    except MonitoringError as exc:
        return PerformanceEvaluationResult(
            perf_eval_id=eval_id,
            deployment_id=deployment_id,
            release_id=release_id,
            task=task,
            status="INVALID",
            labeled_count=n,
            matched_prediction_count=n,
            min_samples_required=min_samples,
            warnings=[exc.message],
            evaluated_at=now_iso,
            message=f"Performance evaluation invalid: {exc.message}",
        )

    return PerformanceEvaluationResult(
        perf_eval_id=eval_id,
        deployment_id=deployment_id,
        release_id=release_id,
        task=task,
        status="OK",
        labeled_count=n,
        matched_prediction_count=n,
        min_samples_required=min_samples,
        metrics=metrics,
        warnings=warnings,
        evaluated_at=now_iso,
        message=f"Evaluated {n} labeled predictions cleanly for task '{task}'.",
    )


def evaluate_deployment_performance(
    deployment_id: str,
    *,
    database_url: str | None = None,
    task: str | None = None,
    min_samples: int = 10,
    since: datetime | None = None,
    until: datetime | None = None,
    class_labels: Sequence[str] | None = None,
    evaluation_adapter: PerformanceEvaluationAdapter | None = None,
    registry: MonitoringAdapterRegistry | None = None,
    persist: bool = True,
) -> PerformanceEvaluationResult:
    """Join delayed labels with persisted prediction outcomes and compute task metrics."""
    db_url = resolve_monitoring_database_url(database_url)
    ensure_monitoring_tables(db_url)

    mon_repo = MonitoringRepository(db_url)
    try:
        dep_rec = mon_repo.get_deployment(deployment_id)
        if dep_rec is None:
            raise MonitoringError(
                f"Deployment not found: '{deployment_id}'.",
                details={"deployment_id": deployment_id},
            )
        meta = dep_rec.deployment_metadata
        resolved_labels = (
            list(class_labels)
            if class_labels is not None
            else (
                [str(c) for c in meta["class_labels"]]
                if isinstance(meta.get("class_labels"), list)
                else None
            )
        )
        pairs = mon_repo.fetch_labeled_prediction_pairs(deployment_id, since=since, until=until)
        outcome_task = next(
            (out.task for _, out, _ in pairs if out is not None and out.task),
            None,
        )
        resolved_task = (
            task
            or (str(meta["task"]) if meta.get("task") else None)
            or outcome_task
            or "classification"
        )
        y_true: list[Any] = []
        y_pred: list[Any] = []
        skipped = 0
        warnings: list[str] = []

        for lbl_rec, outcome_item, pred_rec in pairs:
            if pred_rec.status != "SUCCESS" or outcome_item is None:
                skipped += 1
                continue
            y_true.append(lbl_rec.true_label)
            y_pred.append(outcome_item.predicted_value)

        if skipped > 0:
            warnings.append(
                f"Excluded {skipped} labeled record(s) lacking recorded prediction outcomes "
                "(e.g. failed prediction or outcome capture disabled)."
            )

        now_iso = datetime.now(tz=UTC).isoformat()
        eval_id = f"perf_{uuid.uuid4().hex[:14]}"
        win_start = pairs[0][0].recorded_at if pairs else (since.isoformat() if since else None)
        win_end = pairs[-1][0].recorded_at if pairs else (until.isoformat() if until else None)

        if len(y_true) == 0 or len(y_true) < min_samples:
            result = PerformanceEvaluationResult(
                perf_eval_id=eval_id,
                deployment_id=dep_rec.deployment_id,
                release_id=dep_rec.release_id,
                task=resolved_task,
                status="INSUFFICIENT_DATA",
                labeled_count=len(pairs),
                matched_prediction_count=len(y_true),
                invalid_count=skipped,
                min_samples_required=min_samples,
                warnings=[
                    *warnings,
                    f"Matched {len(y_true)} labeled prediction(s); requires >= {min_samples}.",
                ],
                window_start=win_start,
                window_end=win_end,
                evaluated_at=now_iso,
                message=(
                    f"Insufficient matched predictions ({len(y_true)} < {min_samples}) "
                    f"for deployment '{deployment_id}'."
                ),
            )
        else:
            reg = registry or build_default_registry()
            adapter = evaluation_adapter or reg.resolve_evaluation_adapter(resolved_task)
            try:
                metrics, eval_warnings = adapter.evaluate(
                    y_true, y_pred, class_labels=resolved_labels
                )
                result = PerformanceEvaluationResult(
                    perf_eval_id=eval_id,
                    deployment_id=dep_rec.deployment_id,
                    release_id=dep_rec.release_id,
                    task=resolved_task,
                    status="OK",
                    labeled_count=len(pairs),
                    matched_prediction_count=len(y_true),
                    invalid_count=skipped,
                    min_samples_required=min_samples,
                    metrics=metrics,
                    warnings=[*warnings, *eval_warnings],
                    window_start=win_start,
                    window_end=win_end,
                    evaluated_at=now_iso,
                    message=(
                        f"Evaluated {len(y_true)} matched predictions for "
                        f"deployment '{deployment_id}'."
                    ),
                )
            except MonitoringError as exc:
                result = PerformanceEvaluationResult(
                    perf_eval_id=eval_id,
                    deployment_id=dep_rec.deployment_id,
                    release_id=dep_rec.release_id,
                    task=resolved_task,
                    status="INVALID",
                    labeled_count=len(pairs),
                    matched_prediction_count=len(y_true),
                    invalid_count=skipped,
                    min_samples_required=min_samples,
                    warnings=[*warnings, exc.message],
                    window_start=win_start,
                    window_end=win_end,
                    evaluated_at=now_iso,
                    message=f"Performance evaluation failed validation: {exc.message}",
                )

        if persist:
            mon_repo.record_performance_evaluation(result)
        return result
    finally:
        mon_repo.close()
