"""CLI subcommands for candidate manifest operations (``mship candidate``)."""

from pathlib import Path
from typing import Annotated

import typer

from modelship.candidate.manifest import validate_manifest_integrity
from modelship.exceptions import ModelShipError

candidate_app = typer.Typer(
    name="candidate",
    help="Validate and inspect model release candidates.",
    no_args_is_help=True,
)


@candidate_app.command("validate")
def validate_candidate_cmd(
    manifest_path: Annotated[
        Path,
        typer.Argument(help="Path to the candidate manifest JSON file."),
    ],
    base_dir: Annotated[
        Path | None,
        typer.Option(
            "--base-dir",
            help="Base directory for relative artifact paths (defaults to manifest parent).",
        ),
    ] = None,
) -> None:
    """Validate a candidate manifest and verify its checkpoint SHA-256."""
    try:
        manifest = validate_manifest_integrity(manifest_path, base_dir=base_dir)
    except ModelShipError as exc:
        typer.echo(f"Validation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(
        f"Valid candidate '{manifest.candidate_id}' "
        f"(schema={manifest.schema_version}, checkpoint_sha256={manifest.checkpoint.sha256})"
    )
