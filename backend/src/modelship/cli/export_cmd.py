"""CLI subcommands for exporting verified releases and validating exports."""

import json
from pathlib import Path
from typing import Annotated

import typer

from modelship.deploy.exporter import (
    ONNXExporter,
    list_exports,
    load_export_record,
    verify_onnx_export,
)
from modelship.exceptions import ModelShipError
from modelship.receipts.signing import load_trust_policy

export_app = typer.Typer(
    name="export",
    help="Export verified model releases (e.g., to ONNX) and validate inference parity.",
    no_args_is_help=True,
)


@export_app.command("create")
def create_export_cmd(
    release_id: Annotated[str, typer.Argument(help="Verified release ID to export.")],
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root exports directory override."),
    ] = None,
    releases_dir: Annotated[
        Path | None,
        typer.Option("--releases-dir", help="Root releases directory override."),
    ] = None,
    keys_dir: Annotated[
        Path | None,
        typer.Option("--keys-dir", help="Keys directory for signature verification."),
    ] = None,
    trust_policy_path: Annotated[
        Path | None,
        typer.Option("--trust-policy", help="TrustPolicy JSON path override."),
    ] = None,
    require_signature: Annotated[
        bool,
        typer.Option("--require-signature", help="Require a trusted signature on the release."),
    ] = False,
    export_id: Annotated[
        str | None,
        typer.Option("--export-id", help="Explicit unique export identifier."),
    ] = None,
    opset: Annotated[
        int,
        typer.Option("--opset", help="Target ONNX opset version."),
    ] = 18,
    atol: Annotated[
        float,
        typer.Option("--atol", help="Absolute parity tolerance."),
    ] = 1e-4,
    rtol: Annotated[
        float,
        typer.Option("--rtol", help="Relative parity tolerance."),
    ] = 1e-4,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print ExportRecord JSON."),
    ] = False,
) -> None:
    """Export a verified release artifact to ONNX and verify structural/numerical parity."""
    try:
        policy = load_trust_policy(trust_policy_path=trust_policy_path)
        if require_signature:
            policy = policy.model_copy(update={"require_signature": True})

        rec = ONNXExporter().export(
            release_id,
            output_dir=output_dir,
            releases_dir=releases_dir,
            keys_dir=keys_dir,
            trust_policy=policy,
            export_id=export_id,
            opset_version=opset,
            atol=atol,
            rtol=rtol,
        )
    except ModelShipError as exc:
        typer.echo(f"Export failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(rec.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Exported '{rec.export_id}' from release '{rec.release_id}' "
            f"(format={rec.exported_format}, opset={rec.onnx_opset_version}, "
            f"max_abs={rec.validation.max_abs_error:.2e}, "
            f"sha256={rec.exported_sha256[:16]}...)"
        )


@export_app.command("verify")
def verify_export_cmd(
    export_id: Annotated[str, typer.Argument(help="Export identifier to verify.")],
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root exports directory override."),
    ] = None,
    releases_dir: Annotated[
        Path | None,
        typer.Option("--releases-dir", help="Root releases directory override."),
    ] = None,
    atol: Annotated[
        float | None,
        typer.Option("--atol", help="Absolute numerical parity tolerance override."),
    ] = None,
    rtol: Annotated[
        float | None,
        typer.Option("--rtol", help="Relative numerical parity tolerance override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print ExportValidationResult JSON."),
    ] = False,
) -> None:
    """Validate ONNX file digest, structure, ORT load, I/O contract, and parity."""
    try:
        result = verify_onnx_export(
            export_id,
            output_dir=output_dir,
            releases_dir=releases_dir,
            atol=atol,
            rtol=rtol,
        )
    except ModelShipError as exc:
        typer.echo(f"Export verification failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(result.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Export '{export_id}' verification {result.status} "
            f"(max_abs={result.max_abs_error:.2e}, max_rel={result.max_rel_error:.2e})"
        )
        for chk in result.checks:
            typer.echo(f"  [{chk.status}] {chk.check_id}: {chk.message}")

    if result.status != "VALID":
        raise typer.Exit(code=1)


@export_app.command("show")
def show_export_cmd(
    export_id: Annotated[str, typer.Argument(help="Export identifier to inspect.")],
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root exports directory override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print full ExportRecord JSON."),
    ] = False,
) -> None:
    """Display stored metadata for an export."""
    try:
        rec = load_export_record(export_id, output_dir=output_dir)
    except ModelShipError as exc:
        typer.echo(f"Failed to load export: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(rec.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(f"Export ID:      {rec.export_id}")
        typer.echo(f"Release ID:     {rec.release_id}")
        typer.echo(f"Format:         {rec.exported_format} (opset={rec.onnx_opset_version})")
        typer.echo(f"SHA-256:        {rec.exported_sha256}")
        typer.echo(f"Size (bytes):   {rec.exported_size_bytes}")
        typer.echo(f"Inputs:         {rec.input_shapes}")
        typer.echo(f"Outputs:        {rec.output_shapes}")
        typer.echo(
            f"Parity:         {rec.validation.status} "
            f"(max_abs={rec.validation.max_abs_error:.2e}, "
            f"max_rel={rec.validation.max_rel_error:.2e})"
        )


@export_app.command("list")
def list_exports_cmd(
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root exports directory override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print ExportRecord list JSON."),
    ] = False,
) -> None:
    """List all exported model records."""
    try:
        records = list_exports(output_dir=output_dir)
    except ModelShipError as exc:
        typer.echo(f"Failed to list exports: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(
            json.dumps([r.model_dump(mode="python") for r in records], indent=2, sort_keys=True)
        )
        return

    if not records:
        typer.echo("No exports found.")
        return

    for r in records:
        typer.echo(
            f"{r.export_id} | release={r.release_id} | {r.exported_format} | "
            f"{r.validation.status} | sha256={r.exported_sha256[:12]}..."
        )
