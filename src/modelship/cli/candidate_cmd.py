"""CLI subcommands for candidate packaging, verification, and quality gates."""

import json
from pathlib import Path
from typing import Annotated, Any

import typer

from modelship.candidate.manifest import validate_manifest_integrity
from modelship.candidate.packager import create_candidate_from_run
from modelship.candidate.verifier import verify_candidate
from modelship.contracts import ModelMetadata, PreprocessSpec
from modelship.exceptions import ModelShipError
from modelship.gates.config import QualityGateConfig, load_gate_config
from modelship.gates.runner import evaluate_candidate_gate, read_candidate_reports
from modelship.train.model import DeviceOption

candidate_app = typer.Typer(
    name="candidate",
    help="Package, verify, evaluate, and inspect model release candidates.",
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


@candidate_app.command("create")
def create_candidate_cmd(
    run_dir: Annotated[
        Path,
        typer.Option("--run-dir", help="Completed training run directory to package."),
    ],
    candidate_id: Annotated[
        str | None,
        typer.Option("--candidate-id", help="Explicit unique candidate identifier."),
    ] = None,
    version: Annotated[
        str | None,
        typer.Option("--version", help="Override model version in ModelMetadata."),
    ] = None,
    model_metadata_path: Annotated[
        Path | None,
        typer.Option("--model-metadata", help="Optional explicit ModelMetadata JSON path."),
    ] = None,
    preprocess_spec_path: Annotated[
        Path | None,
        typer.Option("--preprocess-spec", help="Optional explicit PreprocessSpec JSON path."),
    ] = None,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root directory where candidate folder is created."),
    ] = None,
    checkpoint_which: Annotated[
        str,
        typer.Option("--checkpoint", help="Which run checkpoint to package ('best' or 'final')."),
    ] = "best",
) -> None:
    """Package a trained model run into a verified release candidate."""
    try:
        mm = (
            ModelMetadata.from_json(model_metadata_path.read_bytes())
            if model_metadata_path is not None
            else None
        )
        pp = (
            PreprocessSpec.from_json(preprocess_spec_path.read_bytes())
            if preprocess_spec_path is not None
            else None
        )
        cand_dir = create_candidate_from_run(
            run_dir,
            candidate_id=candidate_id,
            model_version=version,
            output_dir=output_dir,
            preprocess_spec=pp,
            model_metadata=mm,
            checkpoint_which=checkpoint_which,
        )
    except ModelShipError as exc:
        typer.echo(f"Candidate creation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(f"Candidate created: {cand_dir}")


@candidate_app.command("verify")
def verify_candidate_cmd(
    candidate_path: Annotated[
        Path,
        typer.Argument(help="Path to the candidate package directory."),
    ],
    no_write: Annotated[
        bool,
        typer.Option("--no-write", help="Do not write verification_report.json."),
    ] = False,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Print full verification report as JSON."),
    ] = False,
) -> None:
    """Independently verify candidate manifest, artifacts, metadata, and directory hygiene."""
    report = verify_candidate(candidate_path, write_report=not no_write)
    if as_json:
        typer.echo(json.dumps(report.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        for check in report.checks:
            typer.echo(f"[{check.status}] {check.check_id}: {check.message}")
        typer.echo(
            f"Verification {'PASSED' if report.passed else 'FAILED'} ({len(report.checks)} checks)"
        )

    if not report.passed:
        raise typer.Exit(code=1)


@candidate_app.command("evaluate")
def evaluate_candidate_cmd(
    candidate_path: Annotated[
        Path,
        typer.Argument(help="Path to the candidate package directory."),
    ],
    gate_manifest: Annotated[
        Path | None,
        typer.Option("--gate-manifest", help="Explicit path to gate.json split manifest."),
    ] = None,
    gate_config_file: Annotated[
        Path | None,
        typer.Option("--gate-config", help="Path to quality-gate YAML/JSON config file."),
    ] = None,
    data_dir: Annotated[
        Path | None,
        typer.Option("--data-dir", help="Override MODELSHIP_DATA_DIR."),
    ] = None,
    min_accuracy: Annotated[
        float | None, typer.Option("--min-accuracy", help="Minimum gate accuracy [0..1].")
    ] = None,
    min_macro_f1: Annotated[
        float | None, typer.Option("--min-macro-f1", help="Minimum gate macro F1 [0..1].")
    ] = None,
    min_recall: Annotated[
        float | None, typer.Option("--min-recall", help="Minimum gate macro recall [0..1].")
    ] = None,
    max_model_size_mb: Annotated[
        float | None, typer.Option("--max-size-mb", help="Maximum checkpoint size in MB.")
    ] = None,
    max_latency_ms: Annotated[
        float | None, typer.Option("--max-latency-ms", help="Maximum latency in ms.")
    ] = None,
    measure_latency: Annotated[
        bool, typer.Option("--measure-latency", help="Run single-sample latency benchmark.")
    ] = False,
    device: Annotated[
        DeviceOption, typer.Option("--device", help="Evaluation device: auto, cpu, or cuda.")
    ] = "auto",
    batch_size: Annotated[int, typer.Option("--batch-size", help="Evaluation batch size.")] = 32,
    workers: Annotated[int, typer.Option("--workers", help="DataLoader worker count.")] = 0,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print gate report and decision as JSON.")
    ] = False,
) -> None:
    """Verify a candidate, evaluate it on the independent gate dataset, and run quality gates."""
    try:
        base_cfg = (
            load_gate_config(gate_config_file)
            if gate_config_file is not None
            else QualityGateConfig()
        )
        updates: dict[str, Any] = {}
        if min_accuracy is not None:
            updates["min_accuracy"] = min_accuracy
        if min_macro_f1 is not None:
            updates["min_macro_f1"] = min_macro_f1
        if min_recall is not None:
            updates["min_recall"] = min_recall
        if max_model_size_mb is not None:
            updates["max_model_size_mb"] = max_model_size_mb
        if max_latency_ms is not None:
            updates["max_latency_ms"] = max_latency_ms
        final_cfg = base_cfg.model_copy(update=updates)

        gate_report, decision = evaluate_candidate_gate(
            candidate_path,
            gate_config=final_cfg,
            gate_manifest_path=gate_manifest,
            data_dir=data_dir,
            device=device,
            batch_size=batch_size,
            num_workers=workers,
            measure_latency=measure_latency,
        )
    except ModelShipError as exc:
        typer.echo(f"Evaluation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if as_json:
        payload = {
            "decision": decision.model_dump(mode="python"),
            "gate_report": gate_report.model_dump(mode="python"),
        }
        typer.echo(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for check in gate_report.checks:
            typer.echo(f"[{check.status}] {check.check_id}: {check.message}")
        typer.echo(f"Decision: {decision.decision} | {decision.summary}")

    if decision.decision != "PASS":
        raise typer.Exit(code=1)


@candidate_app.command("report")
def report_candidate_cmd(
    candidate_path: Annotated[
        Path,
        typer.Argument(help="Path to the candidate package directory."),
    ],
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Print stored reports as JSON."),
    ] = False,
) -> None:
    """Display stored verification, gate evaluation, and decision reports for a candidate."""
    try:
        reports = read_candidate_reports(candidate_path)
    except ModelShipError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if as_json:
        serialized = {
            k: (v.model_dump(mode="python") if hasattr(v, "model_dump") else v)
            for k, v in reports.items()
        }
        typer.echo(json.dumps(serialized, indent=2, sort_keys=True))
        return

    cand = reports.get("candidate")
    ver = reports.get("verification_report")
    gate = reports.get("gate_report")
    dec = reports.get("quality_decision")

    if cand is not None:
        typer.echo(
            f"Candidate: {cand.candidate_id} | arch={cand.architecture} | "
            f"version={cand.model_version} | ckpt_sha256={cand.checkpoint_sha256}"
        )
    if ver is not None:
        typer.echo(f"Verification: {'PASS' if ver.passed else 'FAIL'} ({len(ver.checks)} checks)")
    if gate is not None:
        acc = gate.metrics.get("accuracy")
        acc_str = f"{acc:.4f}" if isinstance(acc, (int, float)) else "n/a"
        typer.echo(
            f"Gate Report: decision={gate.decision} | samples={gate.sample_count} | "
            f"accuracy={acc_str}"
        )
    if dec is not None:
        typer.echo(f"Quality Decision: {dec.decision} — {dec.summary}")
    elif ver is None and gate is None:
        typer.echo("No verification or gate reports found yet.")
