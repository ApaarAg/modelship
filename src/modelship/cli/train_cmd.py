"""CLI subcommands for model training and run inspection (``mship train``)."""

import json
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml

from modelship.config import load_config
from modelship.exceptions import ModelShipError, TrainingError
from modelship.train.config import DeviceOption, TrainingConfig
from modelship.train.trainer import train_pets_model

train_app = typer.Typer(
    name="train",
    help="Train ResNet18 on Oxford-IIIT Pets and inspect training runs.",
    no_args_is_help=True,
)


def _load_file_overrides(config_path: Path) -> dict[str, Any]:
    if not config_path.is_file():
        raise TrainingError(
            f"Training config file not found: {config_path}",
            details={"path": str(config_path)},
        )
    raw = config_path.read_text(encoding="utf-8")
    if config_path.suffix.lower() in (".yaml", ".yml"):
        data = yaml.safe_load(raw)
    else:
        data = json.loads(raw)

    if not isinstance(data, dict):
        raise TrainingError(
            f"Training config file must contain a mapping: {config_path}",
            details={"path": str(config_path)},
        )
    return data


@train_app.command("run")
def train_run_cmd(
    config_file: Annotated[
        Path | None,
        typer.Option("--config", help="Optional JSON or YAML training configuration file."),
    ] = None,
    data_dir: Annotated[
        Path | None,
        typer.Option("--data-dir", help="Override MODELSHIP_DATA_DIR."),
    ] = None,
    run_dir: Annotated[
        Path | None,
        typer.Option("--run-dir", help="Explicit output directory for checkpoints and artifacts."),
    ] = None,
    epochs: Annotated[
        int | None,
        typer.Option("--epochs", help="Number of training epochs."),
    ] = None,
    batch_size: Annotated[
        int | None,
        typer.Option("--batch-size", help="Mini-batch size."),
    ] = None,
    learning_rate: Annotated[
        float | None,
        typer.Option("--lr", "--learning-rate", help="AdamW learning rate."),
    ] = None,
    weight_decay: Annotated[
        float | None,
        typer.Option("--weight-decay", help="AdamW weight decay."),
    ] = None,
    seed: Annotated[
        int | None,
        typer.Option("--seed", help="Random seed for reproducibility."),
    ] = None,
    device: Annotated[
        DeviceOption | None,
        typer.Option("--device", help="Execution device: auto, cpu, or cuda."),
    ] = None,
    workers: Annotated[
        int | None,
        typer.Option("--workers", "--num-workers", help="DataLoader worker processes."),
    ] = None,
    patience: Annotated[
        int | None,
        typer.Option("--patience", help="Early stopping patience in epochs."),
    ] = None,
    num_classes: Annotated[
        int | None,
        typer.Option("--num-classes", help="Number of output classes (default: 37)."),
    ] = None,
    amp: Annotated[
        bool | None,
        typer.Option("--amp/--no-amp", help="Enable or disable mixed precision training on CUDA."),
    ] = None,
    no_pretrained: Annotated[
        bool,
        typer.Option("--no-pretrained", help="Train ResNet18 from random initialization."),
    ] = False,
    no_mlflow: Annotated[
        bool,
        typer.Option("--no-mlflow", help="Disable MLflow experiment tracking."),
    ] = False,
) -> None:
    """Train ResNet18 using ModelShip train/val split manifests."""
    try:
        overrides: dict[str, Any] = _load_file_overrides(config_file) if config_file else {}
        if "data_dir" not in overrides:
            overrides["data_dir"] = load_config().data_dir

        cli_updates: dict[str, Any] = {
            "data_dir": data_dir,
            "run_dir": run_dir,
            "epochs": epochs,
            "batch_size": batch_size,
            "learning_rate": learning_rate,
            "weight_decay": weight_decay,
            "seed": seed,
            "device": device,
            "num_workers": workers,
            "early_stopping_patience": patience,
            "num_classes": num_classes,
        }
        for key, value in cli_updates.items():
            if value is not None:
                overrides[key] = value

        if amp is not None:
            overrides["use_amp"] = amp
        if no_pretrained:
            overrides["pretrained"] = False
        if no_mlflow:
            overrides["enable_mlflow"] = False

        cfg = TrainingConfig(**overrides)
        summary = train_pets_model(cfg)
    except ModelShipError as exc:
        typer.echo(f"Training failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:  # noqa: BLE001
        typer.echo(f"Training failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    best = summary["checkpoints"]["best"]
    typer.echo(
        f"Training complete: run_dir={summary['run_dir']}, device={summary['device_used']}, "
        f"best_epoch={summary['best_epoch']}, best_val_acc={summary['best_val_accuracy']:.4f}, "
        f"best_sha256={best['sha256']}"
    )
    mlflow_info = summary.get("mlflow", {})
    if mlflow_info.get("warning"):
        typer.echo(f"Warning: {mlflow_info['warning']}", err=True)


@train_app.command("list")
def train_list_cmd(
    runs_dir: Annotated[
        Path | None,
        typer.Option("--runs-dir", help="Directory containing training runs."),
    ] = None,
) -> None:
    """List recorded training runs and their best validation metrics."""
    try:
        root = runs_dir if runs_dir is not None else (load_config().artifacts_dir / "runs")
    except ModelShipError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if not root.is_dir():
        typer.echo("No training runs found.")
        return

    summaries = sorted(root.glob("*/run_summary.json"))
    if not summaries:
        typer.echo("No training runs found.")
        return

    for summary_path in summaries:
        try:
            data = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            typer.echo(
                f"{summary_path.parent.name} | [corrupt run_summary.json: {exc}]",
                err=True,
            )
            continue
        typer.echo(
            f"{data.get('run_id')} | device={data.get('device_used')} | "
            f"best_epoch={data.get('best_epoch')} | "
            f"best_val_acc={data.get('best_val_accuracy', 0.0):.4f}"
        )


@train_app.command("show")
def train_show_cmd(
    run_dir: Annotated[Path, typer.Argument(help="Path to a training run directory.")],
) -> None:
    """Display ``run_summary.json`` for a completed training run."""
    summary_path = run_dir / "run_summary.json"
    if not summary_path.is_file():
        typer.echo(f"Error: run_summary.json not found in {run_dir}", err=True)
        raise typer.Exit(code=1)
    typer.echo(summary_path.read_text(encoding="utf-8"))
