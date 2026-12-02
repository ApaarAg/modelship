"""CLI subcommands for model experimentation and comparison (``mship experiment``)."""

import json
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.table import Table

from modelship.config import load_config
from modelship.exceptions import ModelShipError
from modelship.preprocess.transforms import AugmentationLevel
from modelship.train.architectures import ArchitectureName
from modelship.train.blocks import ActivationName, NormName, PoolName
from modelship.train.config import (
    OptimizerName,
    SchedulerName,
    TrainingConfig,
    load_config_overrides,
)
from modelship.train.experiments import (
    compare_experiment_runs,
    list_experiment_runs,
    load_experiment_run,
)
from modelship.train.model import DeviceOption
from modelship.train.trainer import train_pets_model

experiment_app = typer.Typer(
    name="experiment",
    help="Run, list, inspect, and compare ModelShip training experiments.",
    no_args_is_help=True,
)


@experiment_app.command("run")
def experiment_run_cmd(
    arch: Annotated[
        ArchitectureName | None,
        typer.Option("--arch", "--architecture", help="Model architecture name."),
    ] = None,
    experiment_name: Annotated[
        str | None,
        typer.Option("--experiment-name", help="Optional MLflow / run experiment label."),
    ] = None,
    config_file: Annotated[
        Path | None,
        typer.Option("--config", help="Optional JSON or YAML experiment configuration file."),
    ] = None,
    data_dir: Annotated[
        Path | None,
        typer.Option("--data-dir", help="Override MODELSHIP_DATA_DIR."),
    ] = None,
    run_dir: Annotated[
        Path | None,
        typer.Option("--run-dir", help="Explicit output directory for run artifacts."),
    ] = None,
    epochs: Annotated[int | None, typer.Option("--epochs", help="Training epochs.")] = None,
    batch_size: Annotated[int | None, typer.Option("--batch-size", help="Batch size.")] = None,
    learning_rate: Annotated[
        float | None, typer.Option("--lr", "--learning-rate", help="Learning rate.")
    ] = None,
    optimizer: Annotated[
        OptimizerName | None, typer.Option("--optimizer", help="adamw, adam, or sgd.")
    ] = None,
    scheduler: Annotated[
        SchedulerName | None,
        typer.Option("--scheduler", help="cosine, step, reduce_on_plateau, or none."),
    ] = None,
    weight_decay: Annotated[
        float | None, typer.Option("--weight-decay", help="Weight decay.")
    ] = None,
    momentum: Annotated[float | None, typer.Option("--momentum", help="SGD momentum.")] = None,
    dropout: Annotated[float | None, typer.Option("--dropout", help="Dropout rate.")] = None,
    norm: Annotated[
        NormName | None, typer.Option("--norm", help="batchnorm, groupnorm, or none.")
    ] = None,
    activation: Annotated[
        ActivationName | None, typer.Option("--activation", help="relu, gelu, or silu.")
    ] = None,
    pool_type: Annotated[
        PoolName | None, typer.Option("--pool", "--pool-type", help="max or avg.")
    ] = None,
    augmentation: Annotated[
        AugmentationLevel | None,
        typer.Option("--augmentation", help="none, standard, or strong."),
    ] = None,
    base_channels: Annotated[
        int | None, typer.Option("--base-channels", help="Base channel width.")
    ] = None,
    num_blocks: Annotated[
        int | None, typer.Option("--num-blocks", help="Number of blocks for custom_cnn.")
    ] = None,
    blocks_per_stage: Annotated[
        int | None, typer.Option("--blocks-per-stage", help="Blocks per stage for deep CNNs.")
    ] = None,
    seed: Annotated[int | None, typer.Option("--seed", help="Random seed.")] = None,
    device: Annotated[
        DeviceOption | None, typer.Option("--device", help="auto, cpu, or cuda.")
    ] = None,
    workers: Annotated[
        int | None, typer.Option("--workers", "--num-workers", help="DataLoader workers.")
    ] = None,
    patience: Annotated[
        int | None, typer.Option("--patience", help="Early stopping patience.")
    ] = None,
    num_classes: Annotated[
        int | None, typer.Option("--num-classes", help="Output classes (default: 37).")
    ] = None,
    amp: Annotated[
        bool | None, typer.Option("--amp/--no-amp", help="Enable/disable CUDA AMP.")
    ] = None,
    pretrained: Annotated[
        bool | None,
        typer.Option("--pretrained/--no-pretrained", help="Use ImageNet weights (resnet18 only)."),
    ] = None,
    no_mlflow: Annotated[
        bool, typer.Option("--no-mlflow", help="Disable MLflow experiment tracking.")
    ] = False,
) -> None:
    """Run a configured model architecture experiment on train/val manifests."""
    try:
        overrides: dict[str, Any] = load_config_overrides(config_file) if config_file else {}
        if "data_dir" not in overrides:
            overrides["data_dir"] = load_config().data_dir

        cli_updates: dict[str, Any] = {
            "architecture": arch,
            "experiment_name": experiment_name,
            "data_dir": data_dir,
            "run_dir": run_dir,
            "epochs": epochs,
            "batch_size": batch_size,
            "learning_rate": learning_rate,
            "optimizer": optimizer,
            "scheduler": scheduler,
            "weight_decay": weight_decay,
            "momentum": momentum,
            "dropout": dropout,
            "norm": norm,
            "activation": activation,
            "pool_type": pool_type,
            "augmentation": augmentation,
            "base_channels": base_channels,
            "num_blocks": num_blocks,
            "blocks_per_stage": blocks_per_stage,
            "seed": seed,
            "device": device,
            "num_workers": workers,
            "early_stopping_patience": patience,
            "num_classes": num_classes,
            "use_amp": amp,
            "pretrained": pretrained,
        }
        for key, value in cli_updates.items():
            if value is not None:
                overrides[key] = value
        if no_mlflow:
            overrides["enable_mlflow"] = False

        cfg = TrainingConfig(**overrides)
        summary = train_pets_model(cfg)
    except ModelShipError as exc:
        typer.echo(f"Experiment failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:  # noqa: BLE001
        typer.echo(f"Experiment failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    model_info = summary.get("model_summary") or {}
    typer.echo(
        f"Experiment complete: run_id={summary['run_id']}, arch={summary['architecture']}, "
        f"params={model_info.get('total_params')}, best_epoch={summary['best_epoch']}, "
        f"best_val_acc={summary['best_val_accuracy']:.4f}, "
        f"best_sha256={summary['checkpoints']['best']['sha256']}"
    )
    mlflow_info = summary.get("mlflow", {})
    if mlflow_info.get("warning"):
        typer.echo(f"Warning: {mlflow_info['warning']}", err=True)


@experiment_app.command("list")
def experiment_list_cmd(
    runs_dir: Annotated[
        Path | None,
        typer.Option("--runs-dir", help="Directory containing experiment runs."),
    ] = None,
) -> None:
    """List recorded experiment runs."""
    try:
        valid_runs, corrupt_runs = list_experiment_runs(runs_dir=runs_dir)
    except ModelShipError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    for bad in corrupt_runs:
        typer.echo(f"{bad['run_id']} | [corrupt run_summary.json: {bad['error']}]", err=True)

    if not valid_runs:
        typer.echo("No experiment runs found.")
        return

    for run in valid_runs:
        hparams = run.get("hyperparameters", {})
        model_info = run.get("model_summary") or {}
        typer.echo(
            f"{run.get('run_id')} | arch={run.get('architecture', 'resnet18')} | "
            f"opt={hparams.get('optimizer', 'adamw')} | "
            f"params={model_info.get('total_params', '-')} | "
            f"best_val_acc={float(run.get('best_val_accuracy', 0.0)):.4f}"
        )


@experiment_app.command("show")
def experiment_show_cmd(
    run_id: Annotated[str, typer.Argument(help="Run ID or path to a run directory.")],
    runs_dir: Annotated[
        Path | None,
        typer.Option("--runs-dir", help="Directory containing experiment runs."),
    ] = None,
) -> None:
    """Show the full ``run_summary.json`` for a specific experiment run."""
    try:
        data = load_experiment_run(run_id, runs_dir=runs_dir)
    except ModelShipError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(json.dumps(data, indent=2, sort_keys=True))


@experiment_app.command("compare")
def experiment_compare_cmd(
    run_ids: Annotated[
        list[str] | None,
        typer.Argument(help="Run IDs or paths to compare (defaults to all runs in --runs-dir)."),
    ] = None,
    runs_dir: Annotated[
        Path | None,
        typer.Option("--runs-dir", help="Directory containing experiment runs."),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Output comparison as JSON."),
    ] = False,
) -> None:
    """Compare multiple experiment runs sorted by validation accuracy."""
    try:
        rows = compare_experiment_runs(run_ids or None, runs_dir=runs_dir)
    except ModelShipError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if as_json:
        typer.echo(json.dumps(rows, indent=2, sort_keys=True))
        return

    table = Table(title="ModelShip Experiment Comparison")
    table.add_column("Run ID")
    table.add_column("Arch")
    table.add_column("Params", justify="right")
    table.add_column("Opt/Sched")
    table.add_column("Val Acc", justify="right")
    table.add_column("Macro F1", justify="right")
    table.add_column("Val Loss", justify="right")
    table.add_column("Gap", justify="right")

    for row in rows:
        macro_f1 = f"{row['macro_f1']:.4f}" if row["macro_f1"] is not None else "-"
        gap = (
            f"{row['train_val_accuracy_gap']:+.4f}"
            if row["train_val_accuracy_gap"] is not None
            else "-"
        )
        params = f"{row['total_params']:,}" if row["total_params"] is not None else "-"
        table.add_row(
            str(row["run_id"]),
            str(row["architecture"]),
            params,
            f"{row['optimizer']}/{row['scheduler']}",
            f"{row['best_val_accuracy']:.4f}",
            macro_f1,
            f"{row['best_val_loss']:.4f}",
            gap,
        )

    Console().print(table)
