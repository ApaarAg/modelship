"""CLI subcommands for deployment packaging, verification, migrations, and lifecycle."""

import json
from pathlib import Path
from typing import Annotated

import typer

from modelship.deploy.manager import (
    DeployMode,
    deploy_start,
    get_active_deployment_for_env,
    get_deployment_status,
    list_deployments_for_env,
    list_prediction_records,
    migrate_deploy_database,
    stop_local_deployment,
)
from modelship.deploy.models import PersistenceMode
from modelship.deploy.package import create_deployment_package, verify_deployment_package
from modelship.exceptions import ModelShipError
from modelship.receipts.signing import load_trust_policy

deploy_app = typer.Typer(
    name="deploy",
    help="Package, verify, migrate, start, and inspect local model deployments.",
    no_args_is_help=True,
)


@deploy_app.command("migrate")
def migrate_db_cmd(
    database_url: Annotated[
        str | None,
        typer.Option("--database-url", help="Target SQLAlchemy/PostgreSQL database URL."),
    ] = None,
) -> None:
    """Apply Alembic database migrations explicitly."""
    try:
        resolved = migrate_deploy_database(database_url=database_url)
    except (ModelShipError, RuntimeError) as exc:
        typer.echo(f"Database migration failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Database migrations applied cleanly (url={resolved.split('@')[-1]}).")


@deploy_app.command("package")
def package_deployment_cmd(
    release_id: Annotated[str, typer.Argument(help="Verified release ID to package.")],
    environment: Annotated[
        str,
        typer.Option("--environment", help="Target promoted environment."),
    ] = "staging",
    export_id: Annotated[
        str | None,
        typer.Option("--export-id", help="Explicit validated ONNX export ID."),
    ] = None,
    promotion_id: Annotated[
        str | None,
        typer.Option("--promotion-id", help="Explicit PromotionAuthorization ID."),
    ] = None,
    package_id: Annotated[
        str | None,
        typer.Option("--package-id", help="Explicit unique deployment package ID."),
    ] = None,
    output_dir: Annotated[
        Path | None,
        typer.Option("--output-dir", help="Root deployment packages directory override."),
    ] = None,
    releases_dir: Annotated[
        Path | None,
        typer.Option("--releases-dir", help="Root releases directory override."),
    ] = None,
    exports_dir: Annotated[
        Path | None,
        typer.Option("--exports-dir", help="Root exports directory override."),
    ] = None,
    keys_dir: Annotated[
        Path | None,
        typer.Option("--keys-dir", help="Optional keys directory for signature lookup."),
    ] = None,
    trust_policy_path: Annotated[
        Path | None,
        typer.Option("--trust-policy", help="Optional TrustPolicy JSON path."),
    ] = None,
    require_signature: Annotated[
        bool,
        typer.Option("--require-signature", help="Require valid trusted signature."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print DeploymentManifest JSON."),
    ] = False,
) -> None:
    """Create a self-contained, independently verifiable deployment package."""
    try:
        policy = None
        if trust_policy_path is not None or require_signature:
            policy = load_trust_policy(trust_policy_path=trust_policy_path)
            if require_signature:
                policy = policy.model_copy(update={"require_signature": True})

        pkg_dir, manifest = create_deployment_package(
            release_id,
            environment=environment,
            export_id=export_id,
            promotion_id=promotion_id,
            package_id=package_id,
            output_dir=output_dir,
            releases_dir=releases_dir,
            exports_dir=exports_dir,
            keys_dir=keys_dir,
            trust_policy=policy,
        )
    except ModelShipError as exc:
        typer.echo(f"Deployment packaging failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        payload = {"package_dir": str(pkg_dir), "manifest": manifest.model_dump(mode="python")}
        typer.echo(json.dumps(payload, indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Packaged '{manifest.package_id}' for env='{manifest.environment}' at {pkg_dir} "
            f"(model_sha256={manifest.model_sha256[:12]}...)"
        )


@deploy_app.command("verify")
def verify_deployment_cmd(
    package_path: Annotated[Path, typer.Argument(help="Path to the deployment package directory.")],
    keys_dir: Annotated[
        Path | None,
        typer.Option("--keys-dir", help="Optional public keys directory."),
    ] = None,
    trust_policy_path: Annotated[
        Path | None,
        typer.Option("--trust-policy", help="Optional TrustPolicy JSON path."),
    ] = None,
    require_signature: Annotated[
        bool,
        typer.Option("--require-signature", help="Require valid trusted signature."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print verified DeploymentManifest JSON."),
    ] = False,
) -> None:
    """Independently verify a deployment package's receipts, digests, and safety."""
    try:
        policy = None
        if trust_policy_path is not None or require_signature:
            policy = load_trust_policy(trust_policy_path=trust_policy_path)
            if require_signature:
                policy = policy.model_copy(update={"require_signature": True})

        manifest = verify_deployment_package(
            package_path,
            keys_dir=keys_dir,
            trust_policy=policy,
        )
    except ModelShipError as exc:
        typer.echo(f"Deployment package verification failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(manifest.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Verified deployment package '{manifest.package_id}' "
            f"(release={manifest.release_id}, env={manifest.environment}, "
            f"model_sha256={manifest.model_sha256[:12]}...)"
        )


@deploy_app.command("start")
def start_deployment_cmd(
    package_path: Annotated[Path, typer.Argument(help="Verified deployment package directory.")],
    environment: Annotated[
        str,
        typer.Option("--environment", help="Target deployment environment."),
    ] = "staging",
    mode: Annotated[
        DeployMode,
        typer.Option(
            "--mode", help="Local deployment backend ('local-uvicorn' or 'docker-compose')."
        ),
    ] = "local-uvicorn",
    database_url: Annotated[
        str | None,
        typer.Option("--database-url", help="Target PostgreSQL/SQLAlchemy database URL."),
    ] = None,
    host: Annotated[str, typer.Option("--host", help="Bind host address.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="Serving HTTP port.")] = 8000,
    persistence_mode: Annotated[
        PersistenceMode,
        typer.Option("--persistence-mode", help="'serve_unrecorded' or 'fail_closed'."),
    ] = "serve_unrecorded",
    keys_dir: Annotated[
        Path | None,
        typer.Option("--keys-dir", help="Optional public keys directory."),
    ] = None,
    trust_policy_path: Annotated[
        Path | None,
        typer.Option("--trust-policy", help="Optional TrustPolicy JSON path."),
    ] = None,
    require_signature: Annotated[
        bool,
        typer.Option("--require-signature", help="Require valid trusted signature."),
    ] = False,
    deployment_id: Annotated[
        str | None,
        typer.Option("--deployment-id", help="Explicit unique deployment ID."),
    ] = None,
    ready_timeout: Annotated[
        float,
        typer.Option("--ready-timeout", help="Seconds to wait for /health/ready."),
    ] = 25.0,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print active DeploymentRecord JSON."),
    ] = False,
) -> None:
    """Verify package, start serving runtime, wait for readiness, and persist ACTIVE deployment."""
    try:
        record = deploy_start(
            package_path,
            environment=environment,
            mode=mode,
            database_url=database_url,
            host=host,
            port=port,
            persistence_mode=persistence_mode,
            keys_dir=keys_dir,
            trust_policy_path=trust_policy_path,
            require_signature=require_signature,
            deployment_id=deployment_id,
            ready_timeout_seconds=ready_timeout,
        )
    except ModelShipError as exc:
        typer.echo(f"Deployment failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(record.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Deployment {record.status}: {record.deployment_id} "
            f"(env={record.environment}, release={record.release_id}, "
            f"backend={record.runtime_backend})"
        )


@deploy_app.command("stop")
def stop_deployment_cmd(
    deployment_id: Annotated[str, typer.Argument(help="Local deployment ID to stop.")],
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print JSON output."),
    ] = False,
) -> None:
    """Stop a locally started deployment process or Compose stack."""
    try:
        res = stop_local_deployment(deployment_id)
    except ModelShipError as exc:
        typer.echo(f"Failed to stop deployment: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(res, indent=2, sort_keys=True))
    else:
        typer.echo(f"Stopped deployment '{res['deployment_id']}' (mode={res['mode']}).")


@deploy_app.command("status")
def status_deployment_cmd(
    deployment_id: Annotated[str, typer.Argument(help="Deployment ID to inspect.")],
    database_url: Annotated[
        str | None,
        typer.Option("--database-url", help="Target SQLAlchemy database URL."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print DeploymentRecord JSON."),
    ] = False,
) -> None:
    """Report durable deployment status from the database."""
    try:
        rec = get_deployment_status(deployment_id, database_url=database_url)
    except ModelShipError as exc:
        typer.echo(f"Failed to query deployment: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(rec.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Deployment '{rec.deployment_id}': status={rec.status} env={rec.environment} "
            f"release={rec.release_id} export={rec.export_id}"
        )


@deploy_app.command("list")
def list_deployments_cmd(
    environment: Annotated[
        str | None,
        typer.Option("--environment", help="Optional environment filter."),
    ] = None,
    database_url: Annotated[
        str | None,
        typer.Option("--database-url", help="Target SQLAlchemy database URL."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print DeploymentRecord list JSON."),
    ] = False,
) -> None:
    """List durable deployment records."""
    try:
        records = list_deployments_for_env(environment=environment, database_url=database_url)
    except ModelShipError as exc:
        typer.echo(f"Failed to list deployments: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(
            json.dumps([r.model_dump(mode="python") for r in records], indent=2, sort_keys=True)
        )
        return

    if not records:
        typer.echo("No deployments found.")
        return

    for r in records:
        typer.echo(
            f"{r.deployment_id} | env={r.environment} | status={r.status} | "
            f"release={r.release_id} | backend={r.runtime_backend}"
        )


@deploy_app.command("active")
def active_deployment_cmd(
    environment: Annotated[
        str,
        typer.Option("--environment", help="Target environment."),
    ] = "staging",
    database_url: Annotated[
        str | None,
        typer.Option("--database-url", help="Target SQLAlchemy database URL."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print active DeploymentRecord JSON."),
    ] = False,
) -> None:
    """Show the currently ACTIVE deployment for an environment."""
    try:
        rec = get_active_deployment_for_env(environment=environment, database_url=database_url)
    except ModelShipError as exc:
        typer.echo(f"Failed to query active deployment: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if rec is None:
        if json_output:
            typer.echo("null")
        else:
            typer.echo(f"No active deployment for environment '{environment}'.")
        raise typer.Exit(code=1)

    if json_output:
        typer.echo(json.dumps(rec.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Active deployment in '{environment}': {rec.deployment_id} "
            f"(release={rec.release_id}, export={rec.export_id}, completed_at={rec.completed_at})"
        )


@deploy_app.command("records")
def deployment_records_cmd(
    deployment_id: Annotated[str, typer.Argument(help="Deployment ID whose predictions to list.")],
    limit: Annotated[int, typer.Option("--limit", help="Maximum records to fetch.")] = 50,
    database_url: Annotated[
        str | None,
        typer.Option("--database-url", help="Target SQLAlchemy database URL."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print PredictionRecord list JSON."),
    ] = False,
) -> None:
    """List durable prediction telemetry records for a deployment."""
    try:
        preds = list_prediction_records(deployment_id, limit=limit, database_url=database_url)
    except ModelShipError as exc:
        typer.echo(f"Failed to load prediction records: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(
            json.dumps([p.model_dump(mode="python") for p in preds], indent=2, sort_keys=True)
        )
        return

    if not preds:
        typer.echo(f"No prediction records found for deployment '{deployment_id}'.")
        return

    for p in preds:
        typer.echo(
            f"{p.prediction_id} | {p.status} | batch={p.batch_size} | "
            f"{p.latency_ms:.2f}ms | {p.requested_at}"
        )
