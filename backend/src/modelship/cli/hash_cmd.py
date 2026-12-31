"""CLI subcommands for SHA-256 hashing (``mship hash``)."""

from pathlib import Path
from typing import Annotated

import typer

from modelship.exceptions import ModelShipError
from modelship.hashing import hash_directory, hash_file

hash_app = typer.Typer(
    name="hash",
    help="Compute deterministic SHA-256 digests for files and directories.",
    no_args_is_help=True,
)


@hash_app.command("file")
def hash_file_cmd(
    path: Annotated[Path, typer.Argument(help="Path to the file to hash.")],
) -> None:
    """Compute the SHA-256 digest of a file."""
    try:
        digest = hash_file(path)
    except ModelShipError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(digest)


@hash_app.command("directory")
def hash_directory_cmd(
    path: Annotated[Path, typer.Argument(help="Path to the directory to hash.")],
) -> None:
    """Compute a deterministic SHA-256 digest for a directory."""
    try:
        digest = hash_directory(path)
    except ModelShipError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(digest)
