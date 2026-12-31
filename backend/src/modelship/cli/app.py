"""Typer CLI entry point for ModelShip (``mship``)."""

from pathlib import Path
from typing import Annotated

import typer

from modelship.cli.candidate_cmd import candidate_app
from modelship.cli.data_cmd import data_app
from modelship.cli.deploy_cmd import deploy_app
from modelship.cli.doctor import run_doctor
from modelship.cli.experiment_cmd import experiment_app
from modelship.cli.export_cmd import export_app
from modelship.cli.hash_cmd import hash_app
from modelship.cli.model_cmd import model_app
from modelship.cli.monitor_cmd import monitor_app
from modelship.cli.release_cmd import release_app
from modelship.cli.train_cmd import train_app
from modelship.cli.worker_cmd import worker_app
from modelship.version import __version__

app = typer.Typer(
    name="mship",
    help="ModelShip — Open-source ML Release Engineering Toolkit.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(hash_app, name="hash")
app.add_typer(candidate_app, name="candidate")
app.add_typer(data_app, name="data")
app.add_typer(train_app, name="train")
app.add_typer(experiment_app, name="experiment")
app.add_typer(model_app, name="model")
app.add_typer(release_app, name="release")
app.add_typer(export_app, name="export")
app.add_typer(deploy_app, name="deploy")
app.add_typer(monitor_app, name="monitor")
app.add_typer(worker_app, name="worker")


@app.command()
def version() -> None:
    """Print the installed ModelShip version."""
    typer.echo(f"modelship {__version__}")


@app.command()
def doctor(
    env_file: Annotated[
        Path | None,
        typer.Option(
            "--env-file",
            help="Optional path to an explicit .env configuration file.",
        ),
    ] = None,
    create_dirs: Annotated[
        bool,
        typer.Option(
            "--create-dirs",
            help="Create missing required ModelShip directories.",
        ),
    ] = False,
) -> None:
    """Run environment, configuration, and directory health checks."""
    results = run_doctor(env_file=env_file, create_missing=create_dirs)
    all_passed = True

    for check in results:
        status = "PASS" if check.passed else "FAIL"
        typer.echo(f"[{status}] {check.name}: {check.detail}")
        if not check.passed:
            all_passed = False

    if not all_passed:
        raise typer.Exit(code=1)


def main() -> None:
    """Console script entry point for ``mship``."""
    app()
