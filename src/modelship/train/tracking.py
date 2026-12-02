"""MLflow 3 experiment tracking integration (tracking only, no Registry)."""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from modelship.config import load_config
from modelship.logging import get_logger
from modelship.train.config import TrainingConfig

logger = get_logger("train.tracking")


class MLflowTracker:
    """Best-effort MLflow 3 SQLite tracker that never crashes training on unavailability."""

    def __init__(self, config: TrainingConfig) -> None:
        self.config = config
        self.enabled = config.enable_mlflow
        self.available = False
        self.warning: str | None = None
        self.run_id: str | None = None
        self.tracking_uri: str | None = None
        self._mlflow: Any = None
        self._active_run: Any = None

    def start(
        self,
        *,
        split_manifest_digests: dict[str, str],
        model_summary: dict[str, Any] | None = None,
        preprocess_spec_sha256: str | None = None,
    ) -> None:
        """Start an MLflow run and log architecture, hyperparameters, and dataset metadata."""
        if not self.enabled:
            return

        try:
            import mlflow

            app_cfg = load_config()
            self.tracking_uri = (
                self.config.mlflow_tracking_uri or app_cfg.resolved_mlflow_tracking_uri
            )
            experiment_name = (
                self.config.mlflow_experiment_name
                or self.config.experiment_name
                or app_cfg.mlflow_experiment_name
            )

            mlflow.set_tracking_uri(self.tracking_uri)
            mlflow.set_experiment(experiment_name)
            self._active_run = mlflow.start_run()
            self._mlflow = mlflow
            self.run_id = self._active_run.info.run_id
            self.available = True

            params: dict[str, Any] = {
                "architecture": self.config.architecture,
                "pretrained": self.config.resolved_pretrained,
                "base_channels": self.config.base_channels,
                "num_blocks": self.config.num_blocks,
                "blocks_per_stage": self.config.blocks_per_stage,
                "stage_channels": (
                    ",".join(str(c) for c in self.config.stage_channels)
                    if self.config.stage_channels
                    else "auto"
                ),
                "activation": self.config.activation,
                "norm": self.config.norm,
                "pool_type": self.config.pool_type,
                "dropout": self.config.dropout,
                "optimizer": self.config.optimizer,
                "scheduler": self.config.scheduler,
                "augmentation": self.config.augmentation,
                "epochs": self.config.epochs,
                "batch_size": self.config.batch_size,
                "learning_rate": self.config.learning_rate,
                "weight_decay": self.config.weight_decay,
                "momentum": self.config.momentum,
                "seed": self.config.seed,
                "device": self.config.device,
                "num_workers": self.config.num_workers,
                "early_stopping_patience": self.config.early_stopping_patience,
                "use_amp": self.config.use_amp,
                "num_classes": self.config.num_classes,
                **{f"manifest_{k}_sha256": v for k, v in split_manifest_digests.items()},
            }
            if preprocess_spec_sha256 is not None:
                params["preprocess_spec_sha256"] = preprocess_spec_sha256
            if model_summary is not None:
                params["total_params"] = model_summary.get("total_params")
                params["trainable_params"] = model_summary.get("trainable_params")
                params["approx_size_mb"] = model_summary.get("approx_size_mb")

            mlflow.log_params(params)
        except Exception as exc:  # noqa: BLE001 - intentional graceful fallback
            self.available = False
            self.warning = f"MLflow tracking unavailable; continuing without tracking: {exc}"
            logger.warning(self.warning, extra={"tracking_uri": self.tracking_uri})

    def log_epoch(self, metrics: dict[str, float], *, step: int) -> None:
        """Log per-epoch metrics if the MLflow run is active."""
        if not self.available or self._mlflow is None:
            return
        try:
            self._mlflow.log_metrics(metrics, step=step)
        except Exception as exc:  # noqa: BLE001
            self.available = False
            self.warning = f"MLflow metric logging failed; disabling tracking: {exc}"
            logger.warning(self.warning)

    def finish(
        self,
        *,
        summary_metrics: dict[str, float],
        best_checkpoint_path: Path,
        extra_artifacts: Sequence[Path] = (),
    ) -> dict[str, Any]:
        """Log final summary metrics + artifacts and close the MLflow run."""
        if self.available and self._mlflow is not None:
            try:
                self._mlflow.log_metrics(summary_metrics)
                if best_checkpoint_path.is_file():
                    self._mlflow.log_artifact(
                        str(best_checkpoint_path),
                        artifact_path="checkpoints",
                    )
                for artifact_file in extra_artifacts:
                    if artifact_file.is_file():
                        self._mlflow.log_artifact(str(artifact_file), artifact_path="metadata")
            except Exception as exc:  # noqa: BLE001
                self.available = False
                self.warning = f"MLflow artifact logging failed: {exc}"
                logger.warning(self.warning)
            finally:
                try:
                    self._mlflow.end_run()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed to close MLflow run cleanly: %s", exc)

        return {
            "enabled": self.enabled,
            "available": self.available,
            "tracking_uri": self.tracking_uri,
            "run_id": self.run_id,
            "warning": self.warning,
        }
