"""CLI subcommands for dataset pipeline operations (``mship data``)."""

import json
from pathlib import Path
from typing import Annotated

import typer

from modelship.config import load_config
from modelship.data.download import pull_pets_dataset
from modelship.data.inspect import inspect_pets_dataset
from modelship.data.sources import PETS_EXPECTED_CLASS_COUNT
from modelship.data.split import DEFAULT_SPLIT_SEED, split_pets_dataset
from modelship.data.status import get_pets_status
from modelship.data.validate import validate_pets_dataset
from modelship.exceptions import ModelShipError

data_app = typer.Typer(
    name="data",
    help="Download, inspect, split, validate, and track the Oxford-IIIT Pets dataset.",
    no_args_is_help=True,
)


def _resolve_data_dir(data_dir: Path | None) -> Path:
    if data_dir is not None:
        return data_dir
    return load_config().data_dir


@data_app.command("pull")
def pull_cmd(
    data_dir: Annotated[
        Path | None,
        typer.Option("--data-dir", help="Override MODELSHIP_DATA_DIR."),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="Re-download archives even if cached."),
    ] = False,
    no_progress: Annotated[
        bool,
        typer.Option("--no-progress", help="Disable download progress bars."),
    ] = False,
) -> None:
    """Download, checksum-verify, and safely extract Oxford-IIIT Pets."""
    try:
        target_dir = _resolve_data_dir(data_dir)
        summary = pull_pets_dataset(
            target_dir,
            force=force,
            show_progress=not no_progress,
        )
    except ModelShipError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    for archive in summary["archives"]:
        source_tag = "cached" if archive["cached"] else "downloaded"
        typer.echo(
            f"[{source_tag}] {archive['filename']} "
            f"(bytes={archive['size_bytes']}, sha256={archive['sha256']}, "
            f"extracted={archive['extracted_files']})"
        )


@data_app.command("inspect")
def inspect_cmd(
    data_dir: Annotated[
        Path | None,
        typer.Option("--data-dir", help="Override MODELSHIP_DATA_DIR."),
    ] = None,
    no_quarantine: Annotated[
        bool,
        typer.Option("--no-quarantine", help="Report invalid images without moving them."),
    ] = False,
) -> None:
    """Inspect extracted images and annotations and generate an inspection report."""
    try:
        target_dir = _resolve_data_dir(data_dir)
        report = inspect_pets_dataset(target_dir, quarantine_invalid=not no_quarantine)
    except ModelShipError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(
        f"Inspected {report['total_valid_images']}/{report['total_annotated']} valid images "
        f"across {report['num_classes']} classes "
        f"(missing={len(report['missing_images'])}, "
        f"corrupted={len(report['corrupted_images'])}, "
        f"duplicates={len(report['duplicate_content_groups'])})"
    )
    typer.echo(f"Report saved to: {report['report_path']}")


@data_app.command("split")
def split_cmd(
    data_dir: Annotated[
        Path | None,
        typer.Option("--data-dir", help="Override MODELSHIP_DATA_DIR."),
    ] = None,
    seed: Annotated[
        int,
        typer.Option("--seed", help="Deterministic random seed for stratified splitting."),
    ] = DEFAULT_SPLIT_SEED,
) -> None:
    """Deterministically split trainval (65/15/20) and lock the official test set."""
    try:
        target_dir = _resolve_data_dir(data_dir)
        summary = split_pets_dataset(target_dir, seed=seed)
    except ModelShipError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    counts = summary["counts"]
    typer.echo(
        f"Splits created (seed={seed}): "
        f"train={counts['train']}, val={counts['val']}, "
        f"gate={counts['gate']}, test={counts['test']} (locked)"
    )


@data_app.command("validate")
def validate_cmd(
    data_dir: Annotated[
        Path | None,
        typer.Option("--data-dir", help="Override MODELSHIP_DATA_DIR."),
    ] = None,
    expected_classes: Annotated[
        int,
        typer.Option("--expected-classes", help="Expected number of distinct classes."),
    ] = PETS_EXPECTED_CLASS_COUNT,
    max_imbalance: Annotated[
        float,
        typer.Option("--max-imbalance", help="Maximum allowed max/min class count ratio."),
    ] = 5.0,
) -> None:
    """Run integrity, leakage, label, corruption, and class-balance checks."""
    try:
        target_dir = _resolve_data_dir(data_dir)
        report = validate_pets_dataset(
            target_dir,
            expected_classes=expected_classes,
            max_imbalance_ratio=max_imbalance,
        )
    except ModelShipError as exc:
        typer.echo(f"Validation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(
        f"Validation PASSED: {report['num_classes']} classes, "
        f"counts={report['split_counts']}, warnings={len(report['warnings'])}"
    )


@data_app.command("status")
def status_cmd(
    data_dir: Annotated[
        Path | None,
        typer.Option("--data-dir", help="Override MODELSHIP_DATA_DIR."),
    ] = None,
) -> None:
    """Show local dataset cache, extraction, inspection, split, and DVC status."""
    try:
        target_dir = _resolve_data_dir(data_dir)
        status = get_pets_status(target_dir)
    except ModelShipError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(json.dumps(status, indent=2, sort_keys=True))
