"""CLI subcommands for inspecting model architectures (``mship model``)."""

import json
from typing import Annotated

import typer

from modelship.exceptions import ModelShipError
from modelship.train.architectures import (
    ArchitectureName,
    build_architecture,
    summarize_model,
)
from modelship.train.blocks import ActivationName, NormName, PoolName

model_app = typer.Typer(
    name="model",
    help="Inspect ModelShip model architectures and parameter budgets.",
    no_args_is_help=True,
)


@model_app.command("summary")
def model_summary_cmd(
    arch: Annotated[
        ArchitectureName,
        typer.Option("--arch", "--architecture", help="Architecture name to inspect."),
    ] = "resnet18",
    num_classes: Annotated[
        int, typer.Option("--num-classes", help="Number of output classes.")
    ] = 37,
    base_channels: Annotated[
        int, typer.Option("--base-channels", help="Base channel width for custom models.")
    ] = 32,
    num_blocks: Annotated[
        int, typer.Option("--num-blocks", help="Number of blocks for custom_cnn.")
    ] = 3,
    blocks_per_stage: Annotated[
        int, typer.Option("--blocks-per-stage", help="Blocks per stage for multi-stage CNNs.")
    ] = 2,
    norm: Annotated[
        NormName, typer.Option("--norm", help="Normalization: batchnorm, groupnorm, or none.")
    ] = "batchnorm",
    activation: Annotated[
        ActivationName, typer.Option("--activation", help="Activation: relu, gelu, or silu.")
    ] = "relu",
    pool_type: Annotated[
        PoolName, typer.Option("--pool", "--pool-type", help="Pooling: max or avg.")
    ] = "max",
    dropout: Annotated[
        float, typer.Option("--dropout", help="Dropout probability in [0.0, 1.0).")
    ] = 0.2,
    as_json: Annotated[bool, typer.Option("--json", help="Print model summary as JSON.")] = False,
) -> None:
    """Build a model architecture offline and report parameter count, size, and output shape."""
    try:
        model = build_architecture(
            arch,
            num_classes=num_classes,
            pretrained=False,
            base_channels=base_channels,
            num_blocks=num_blocks,
            blocks_per_stage=blocks_per_stage,
            norm=norm,
            activation=activation,
            pool_type=pool_type,
            dropout=dropout,
        )
        summary = summarize_model(model, architecture=arch)
    except ModelShipError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if as_json:
        typer.echo(json.dumps(summary, indent=2, sort_keys=True))
        return

    typer.echo(
        f"Architecture: {summary['architecture']} | "
        f"total_params={summary['total_params']:,} | "
        f"trainable={summary['trainable_params']:,} | "
        f"approx_size={summary['approx_size_mb']} MB | "
        f"output_shape={summary['output_shape']}"
    )
