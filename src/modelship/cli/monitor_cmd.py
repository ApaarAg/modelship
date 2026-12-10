"""CLI subcommands for ModelShip production monitoring, drift, labels, and alerts."""

import json
import os
from pathlib import Path
from typing import Annotated, Any, Literal

import typer

from modelship.deploy.manager import (
    get_active_deployment_for_env,
    resolve_deploy_database_url,
)
from modelship.exceptions import ModelShipError
from modelship.monitor.alerts import (
    evaluate_and_persist_alerts,
    list_monitoring_alerts,
    resolve_monitoring_alert,
)
from modelship.monitor.drift import evaluate_input_drift, evaluate_prediction_drift
from modelship.monitor.evaluation import (
    evaluate_deployment_performance,
    ingest_ground_truth_labels,
)
from modelship.monitor.models import (
    AlertStatus,
    AlertThresholdConfig,
    DriftEvaluationResult,
    DriftThresholdConfig,
    GroundTruthLabelInput,
    InputBatchSummary,
    PredictionBatchSummary,
    ReferenceProfile,
)
from modelship.monitor.repository import MonitoringRepository, ensure_monitoring_tables
from modelship.monitor.service import (
    compute_db_metrics_summary,
    create_monitoring_report,
    fetch_live_monitoring_status,
    fetch_live_prometheus_metrics,
    fetch_live_readiness,
    load_reference_profile,
)

monitor_app = typer.Typer(
    name="monitor",
    help="Inspect live/DB metrics, evaluate drift, ingest delayed labels, and manage alerts.",
    no_args_is_help=True,
)
labels_app = typer.Typer(
    name="labels",
    help="Attach delayed ground-truth labels to recorded predictions.",
    no_args_is_help=True,
)
monitor_app.add_typer(labels_app, name="labels")


def _resolve_token(token: str | None) -> str | None:
    if token is not None and token.strip():
        return token.strip()
    env_tok = (
        os.environ.get("MODELSHIP_SERVE_MONITORING_AUTH_TOKEN", "").strip()
        or os.environ.get("MODELSHIP_SERVE_MONITORING_TOKEN", "").strip()
    )
    return env_tok or None


def _parse_cli_label_value(raw: str, *, as_string: bool = False) -> Any:
    cleaned = raw.strip()
    if as_string:
        return cleaned
    if cleaned.startswith("[") and cleaned.endswith("]"):
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            return cleaned
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, str):
            return parsed
        if isinstance(parsed, (int, float)) and not isinstance(parsed, bool):
            return parsed
    except json.JSONDecodeError:
        pass
    return cleaned


def _resolve_deployment_id_arg(
    *,
    deployment_id: str | None,
    environment: str | None,
    database_url: str | None,
) -> str | None:
    if deployment_id is not None:
        return deployment_id
    if environment is not None:
        active = get_active_deployment_for_env(environment=environment, database_url=database_url)
        if active is not None:
            return active.deployment_id
    return None


@monitor_app.command("status")
def monitor_status_cmd(
    url: Annotated[
        str | None,
        typer.Option(
            "--url", help="Base URL of running inference service (e.g. http://127.0.0.1:8000)."
        ),  # noqa: E501
    ] = None,
    deployment_id: Annotated[
        str | None,
        typer.Option("--deployment-id", help="Deployment ID to inspect in the database."),
    ] = None,
    environment: Annotated[
        str | None,
        typer.Option("--environment", help="Resolve active deployment for this environment."),
    ] = None,
    database_url: Annotated[
        str | None,
        typer.Option("--database-url", help="Target SQLAlchemy/PostgreSQL database URL."),
    ] = None,
    token: Annotated[
        str | None,
        typer.Option("--token", help="Optional monitoring bearer auth token."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print structured JSON output."),
    ] = False,
) -> None:
    """Check deployment readiness, live monitoring availability, and open alert counts."""
    auth_tok = _resolve_token(token)
    if url is None and deployment_id is None and environment is None:
        typer.echo("Provide --url, --deployment-id, or --environment.", err=True)
        raise typer.Exit(code=1)

    readiness: dict[str, Any] | None = None
    live_status: dict[str, Any] | None = None
    dep_status_payload: dict[str, Any] | None = None
    open_alert_count: int | None = None
    dep_id = deployment_id

    try:
        db_requested = (
            database_url is not None or deployment_id is not None or environment is not None
        )
        if url is not None:
            readiness = fetch_live_readiness(url)
            try:
                live_status = fetch_live_monitoring_status(url, auth_token=auth_tok)
                if dep_id is None:
                    dep_id = live_status.get("metrics", {}).get("deployment_id")
            except ModelShipError:
                live_status = None

        if db_requested:
            if environment is not None and dep_id is None:
                dep_id = _resolve_deployment_id_arg(
                    deployment_id=None, environment=environment, database_url=database_url
                )
            if dep_id is not None:
                db_url = resolve_deploy_database_url(database_url)
                ensure_monitoring_tables(db_url)
                repo = MonitoringRepository(db_url)
                try:
                    rec = repo.get_deployment(dep_id)
                    if rec is not None:
                        dep_status_payload = rec.model_dump(mode="python")
                    open_alerts = repo.list_alerts(deployment_id=dep_id, status="OPEN")
                    open_alert_count = len(open_alerts)
                finally:
                    repo.close()
    except ModelShipError as exc:
        typer.echo(f"Monitoring status check failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    is_ready = True
    if readiness is not None and readiness.get("ready") is not True:
        is_ready = False
    if dep_status_payload is not None and dep_status_payload.get("status") not in ("ACTIVE", None):
        is_ready = False
    if url is None and dep_status_payload is None:
        typer.echo("No matching deployment found.", err=True)
        raise typer.Exit(code=1)

    result = {
        "deployment_id": dep_id,
        "ready": is_ready,
        "readiness": readiness,
        "live_metrics": live_status.get("metrics") if live_status else None,
        "deployment": dep_status_payload,
        "open_alert_count": open_alert_count,
    }
    if json_output:
        typer.echo(json.dumps(result, indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Monitor Status: deployment={dep_id or 'unknown'} | ready={is_ready} | "
            f"open_alerts={open_alert_count if open_alert_count is not None else 'n/a'}"
        )
        if readiness is not None:
            typer.echo(f"  Live Readiness: {readiness.get('status')} ({readiness.get('detail')})")

    if not is_ready:
        raise typer.Exit(code=1)


@monitor_app.command("metrics")
def monitor_metrics_cmd(
    url: Annotated[
        str | None,
        typer.Option("--url", help="Base URL of running inference service."),
    ] = None,
    deployment_id: Annotated[
        str | None,
        typer.Option("--deployment-id", help="Deployment ID in database."),
    ] = None,
    database_url: Annotated[
        str | None,
        typer.Option("--database-url", help="Target SQLAlchemy/PostgreSQL database URL."),
    ] = None,
    token: Annotated[
        str | None,
        typer.Option("--token", help="Optional monitoring bearer auth token."),
    ] = None,
    raw: Annotated[
        bool,
        typer.Option("--raw", help="Print raw Prometheus text exposition from /metrics."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print DeploymentMetricsSummary JSON."),
    ] = False,
) -> None:
    """Read live Prometheus /metrics or DB-backed deployment metrics summary."""
    auth_tok = _resolve_token(token)
    if url is None and deployment_id is None:
        typer.echo("Provide either --url or --deployment-id.", err=True)
        raise typer.Exit(code=1)
    if raw and url is None:
        typer.echo("--raw requires --url to fetch Prometheus /metrics.", err=True)
        raise typer.Exit(code=1)

    try:
        if raw and url is not None:
            typer.echo(fetch_live_prometheus_metrics(url, auth_token=auth_tok), nl=False)
            return

        if url is not None:
            summary_dict = fetch_live_monitoring_status(url, auth_token=auth_tok)["metrics"]
        else:
            assert deployment_id is not None
            summary_dict = compute_db_metrics_summary(
                deployment_id, database_url=database_url
            ).model_dump(mode="python")
    except ModelShipError as exc:
        typer.echo(f"Failed fetching metrics: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(summary_dict, indent=2, sort_keys=True))
    else:
        lat = summary_dict["latency"]
        p95 = f"{lat['p95_ms']:.2f}ms" if lat.get("p95_ms") is not None else "n/a"
        typer.echo(
            f"Metrics [{summary_dict['deployment_id']}]: "
            f"requests={summary_dict['total_requests']} "
            f"(ok={summary_dict['successful_predictions']}, "
            f"err={summary_dict['failed_predictions']}, rate={summary_dict['error_rate']:.2%}) | "
            f"rps={summary_dict['throughput_rps']:.2f} | p95={p95} | "
            f"available={summary_dict['deployment_available']}"
        )


@monitor_app.command("report")
def monitor_report_cmd(
    deployment_id: Annotated[
        str | None,
        typer.Option("--deployment-id", help="Deployment ID to report on."),
    ] = None,
    url: Annotated[
        str | None,
        typer.Option("--url", help="Optional running inference service base URL."),
    ] = None,
    database_url: Annotated[
        str | None,
        typer.Option("--database-url", help="Target SQLAlchemy/PostgreSQL database URL."),
    ] = None,
    reference: Annotated[
        Path | None,
        typer.Option("--reference", help="Optional ReferenceProfile JSON path for drift checks."),
    ] = None,
    evaluate: Annotated[
        bool,
        typer.Option("--evaluate/--no-evaluate", help="Evaluate delayed ground-truth performance."),
    ] = False,
    min_samples: Annotated[
        int,
        typer.Option("--min-samples", help="Minimum samples for drift/evaluation."),
    ] = 10,
    persist: Annotated[
        bool,
        typer.Option("--persist/--no-persist", help="Persist snapshot, drift & alerts to DB."),
    ] = True,
    fail_on_critical: Annotated[
        bool,
        typer.Option("--fail-on-critical", help="Exit 1 if overall_health is CRITICAL."),
    ] = False,
    output: Annotated[
        Path | None,
        typer.Option("--output", help="Optional path to write report JSON."),
    ] = None,
    token: Annotated[
        str | None,
        typer.Option("--token", help="Optional monitoring bearer auth token."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print MonitoringReport JSON."),
    ] = False,
) -> None:
    """Generate a monitoring report with metrics, drift, optional performance, and alerts."""
    auth_tok = _resolve_token(token)
    try:
        drift_cfg = DriftThresholdConfig(min_samples=max(2, min_samples))
        report = create_monitoring_report(
            deployment_id=deployment_id,
            service_url=url,
            monitoring_auth_token=auth_tok,
            database_url=database_url,
            reference_profile=reference,
            drift_thresholds=drift_cfg,
            evaluate_performance=evaluate,
            min_eval_samples=max(1, min_samples),
            persist=persist,
        )
        if output is not None:
            from modelship.receipts.store import atomic_write_text

            atomic_write_text(
                output,
                json.dumps(report.model_dump(mode="python"), indent=2, sort_keys=True),
            )
    except (ModelShipError, ValueError) as exc:
        typer.echo(f"Monitoring report failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(report.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Report {report.report_id} [{report.deployment_id}]: health={report.overall_health} | "
            f"open_alerts={len(report.open_alerts)}"
        )
        if report.input_drift is not None:
            typer.echo(f"  Input Drift:      {report.input_drift.message}")
        if report.prediction_drift is not None:
            typer.echo(f"  Prediction Drift: {report.prediction_drift.message}")
        if report.performance is not None:
            typer.echo(f"  Performance:      {report.performance.message}")
        for rec in report.recommendations:
            typer.echo(f"  Recommendation:   {rec}")

    if fail_on_critical and report.overall_health == "CRITICAL":
        raise typer.Exit(code=1)


@monitor_app.command("drift")
def monitor_drift_cmd(
    reference: Annotated[
        Path,
        typer.Option("--reference", help="Path to ReferenceProfile JSON."),
    ],
    current: Annotated[
        Path | None,
        typer.Option(
            "--current",
            help="Path to current batch JSON (InputBatchSummary, PredictionBatchSummary, or dict).",
        ),
    ] = None,
    url: Annotated[
        str | None,
        typer.Option("--url", help="Running inference URL to pull current streaming summaries."),
    ] = None,
    deployment_id: Annotated[
        str | None,
        typer.Option("--deployment-id", help="Deployment ID label/DB association."),
    ] = None,
    database_url: Annotated[
        str | None,
        typer.Option("--database-url", help="Optional DB URL to persist drift evaluation."),
    ] = None,
    scope: Annotated[
        Literal["input", "prediction", "both"],
        typer.Option("--scope", help="Evaluate 'input', 'prediction', or 'both'."),
    ] = "both",
    min_samples: Annotated[
        int,
        typer.Option("--min-samples", help="Minimum finite samples required."),
    ] = 30,
    psi_warning: Annotated[float, typer.Option("--psi-warning")] = 0.1,
    psi_critical: Annotated[float, typer.Option("--psi-critical")] = 0.25,
    persist: Annotated[
        bool,
        typer.Option("--persist/--no-persist", help="Persist drift results when DB URL given."),
    ] = False,
    fail_on_drift: Annotated[
        bool,
        typer.Option("--fail-on-drift", help="Exit 1 on CRITICAL, WARNING, or INVALID drift."),
    ] = False,
    token: Annotated[
        str | None,
        typer.Option("--token", help="Optional monitoring bearer auth token."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print DriftEvaluationResult JSON."),
    ] = False,
) -> None:
    """Evaluate statistical input and/or prediction drift against a ReferenceProfile."""
    if current is None and url is None:
        typer.echo("Provide either --current <json> or --url <service_url>.", err=True)
        raise typer.Exit(code=1)

    auth_tok = _resolve_token(token)
    try:
        ref: ReferenceProfile = load_reference_profile(reference)
        cfg = DriftThresholdConfig(
            min_samples=min_samples,
            psi_warning=psi_warning,
            psi_critical=psi_critical,
        )

        cur_input: InputBatchSummary | dict[str, Any] | None = None
        cur_pred: PredictionBatchSummary | dict[str, Any] | None = None
        resolved_dep_id = deployment_id or "unassigned"
        resolved_rel_id: str | None = None

        if url is not None:
            status_payload = fetch_live_monitoring_status(url, auth_token=auth_tok)
            live_metrics = status_payload.get("metrics") or {}
            live_dep_id = live_metrics.get("deployment_id")
            live_rel_id = live_metrics.get("release_id")
            if deployment_id is not None and live_dep_id and deployment_id != live_dep_id:
                raise ModelShipError(
                    f"Live endpoint serves deployment '{live_dep_id}', expected '{deployment_id}'."
                )
            resolved_dep_id = deployment_id or live_dep_id or "unassigned"
            resolved_rel_id = live_rel_id
            if status_payload.get("input_summary") is not None:
                cur_input = InputBatchSummary.model_validate(status_payload["input_summary"])
            if status_payload.get("prediction_summary") is not None:
                cur_pred = PredictionBatchSummary.model_validate(
                    status_payload["prediction_summary"]
                )
        elif current is not None:
            if not current.is_file():
                raise ModelShipError(f"Current batch JSON not found: {current}")
            raw_cur = json.loads(current.read_text(encoding="utf-8"))
            if not isinstance(raw_cur, dict):
                raise ModelShipError("Current batch JSON must be an object.")
            if "input_summary" in raw_cur or "prediction_summary" in raw_cur:
                if raw_cur.get("input_summary") is not None:
                    cur_input = InputBatchSummary.model_validate(raw_cur["input_summary"])
                if raw_cur.get("prediction_summary") is not None:
                    cur_pred = PredictionBatchSummary.model_validate(raw_cur["prediction_summary"])
            elif "adapter_name" in raw_cur and "features" in raw_cur:
                cur_input = InputBatchSummary.model_validate(raw_cur)
            elif "adapter_name" in raw_cur and "valid_count" in raw_cur:
                cur_pred = PredictionBatchSummary.model_validate(raw_cur)
            elif "inputs" in raw_cur or "outputs" in raw_cur:
                cur_input = (
                    raw_cur["inputs"]
                    if (scope in ("input", "both") and "inputs" in raw_cur)
                    else None
                )  # noqa: E501
                cur_pred = (
                    raw_cur["outputs"]
                    if (scope in ("prediction", "both") and "outputs" in raw_cur)
                    else None  # noqa: E501
                )
            else:
                cur_input = raw_cur if scope in ("input", "both") else None
                cur_pred = raw_cur if scope in ("prediction", "both") else None

        results: list[DriftEvaluationResult] = []
        if scope in ("input", "both") and ref.input_summary is not None and cur_input is not None:
            results.append(
                evaluate_input_drift(
                    ref,
                    cur_input,
                    deployment_id=resolved_dep_id,
                    release_id=resolved_rel_id,
                    thresholds=cfg,
                )
            )
        if (
            scope in ("prediction", "both")
            and ref.prediction_summary is not None
            and cur_pred is not None
        ):
            results.append(
                evaluate_prediction_drift(
                    ref,
                    cur_pred,
                    deployment_id=resolved_dep_id,
                    release_id=resolved_rel_id,
                    thresholds=cfg,
                )
            )

        if not results:
            raise ModelShipError(
                "No comparable reference and current summaries found for the requested scope."
            )

        if persist:
            db_url = resolve_deploy_database_url(database_url)
            ensure_monitoring_tables(db_url)
            repo = MonitoringRepository(db_url)
            try:
                for res in results:
                    repo.record_drift_evaluation(res)
            finally:
                repo.close()
    except (ModelShipError, ValueError, OSError) as exc:
        typer.echo(f"Drift evaluation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(
            json.dumps([r.model_dump(mode="python") for r in results], indent=2, sort_keys=True)
        )
    else:
        for r in results:
            typer.echo(f"[{r.scope}] {r.message}")
            for fr in r.feature_results:
                typer.echo(f"  - {fr.message}")

    if any(r.status == "INVALID" for r in results):
        raise typer.Exit(code=1)
    if fail_on_drift and any(r.status in ("WARNING", "CRITICAL", "INVALID") for r in results):
        raise typer.Exit(code=1)


@monitor_app.command("alerts")
def monitor_alerts_cmd(
    deployment_id: Annotated[
        str | None,
        typer.Option("--deployment-id", help="Optional deployment ID filter."),
    ] = None,
    status: Annotated[
        Literal["OPEN", "RESOLVED", "ALL"],
        typer.Option("--status", help="Filter alert status."),
    ] = "OPEN",
    resolve: Annotated[
        str | None,
        typer.Option("--resolve", help="Resolve an OPEN alert by alert_id."),
    ] = None,
    note: Annotated[
        str,
        typer.Option("--note", help="Audit note when resolving an alert."),
    ] = "Resolved via mship monitor alerts.",
    evaluate: Annotated[
        bool,
        typer.Option("--evaluate", help="Run alert evaluation on --deployment-id before listing."),
    ] = False,
    database_url: Annotated[
        str | None,
        typer.Option("--database-url", help="Target SQLAlchemy/PostgreSQL database URL."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print AlertRecord JSON."),
    ] = False,
) -> None:
    """List, evaluate, or manually resolve persisted monitoring alerts."""
    try:
        if resolve is not None:
            resolved = resolve_monitoring_alert(resolve, note=note, database_url=database_url)
            if json_output:
                typer.echo(json.dumps(resolved.model_dump(mode="python"), indent=2, sort_keys=True))
            else:
                typer.echo(
                    f"Resolved alert '{resolved.alert_id}' ({resolved.rule_type}): {resolved.resolution_note}"  # noqa: E501
                )
            return

        if evaluate:
            if deployment_id is None:
                raise ModelShipError("--evaluate requires --deployment-id.")
            metrics = compute_db_metrics_summary(deployment_id, database_url=database_url)
            evaluate_and_persist_alerts(
                deployment_id,
                database_url=database_url,
                metrics=metrics,
                thresholds=AlertThresholdConfig(),
                respect_recorded_thresholds=True,
            )

        status_filter: AlertStatus | None = None if status == "ALL" else status  # type: ignore[assignment]  # noqa: E501
        alerts = list_monitoring_alerts(
            deployment_id=deployment_id,
            status=status_filter,
            database_url=database_url,
        )
    except ModelShipError as exc:
        typer.echo(f"Alert operation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(
            json.dumps([a.model_dump(mode="python") for a in alerts], indent=2, sort_keys=True)
        )
        return

    if not alerts:
        typer.echo("No monitoring alerts found.")
        return

    for a in alerts:
        typer.echo(
            f"{a.alert_id} | {a.status} | {a.severity} | {a.rule_type} | "
            f"count={a.occurrence_count} | {a.explanation}"
        )


@labels_app.command("add")
def add_labels_cmd(
    prediction_id: Annotated[
        str | None,
        typer.Option("--prediction-id", help="Recorded prediction_id to label."),
    ] = None,
    label: Annotated[
        str | None,
        typer.Option(
            "--label",
            help="Ground-truth label (class name/index, float, JSON list, or JSON-quoted string like '\"1\"').",  # noqa: E501
        ),
    ] = None,
    as_string: Annotated[
        bool,
        typer.Option("--as-string", help="Treat --label strictly as a literal string label."),
    ] = False,
    sample_index: Annotated[
        int,
        typer.Option("--sample-index", help="Zero-based index within a batch prediction."),
    ] = 0,
    source: Annotated[
        str,
        typer.Option("--source", help="Audit source of ground-truth label."),
    ] = "cli",
    file: Annotated[
        Path | None,
        typer.Option("--file", help="Path to JSON list or JSONL file of label entries."),
    ] = None,
    skip_duplicates: Annotated[
        bool,
        typer.Option("--skip-duplicates", help="Skip already-labeled prediction IDs."),
    ] = False,
    database_url: Annotated[
        str | None,
        typer.Option("--database-url", help="Target SQLAlchemy/PostgreSQL database URL."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print GroundTruthLabelRecord list JSON."),
    ] = False,
) -> None:
    """Attach delayed ground-truth labels to previously recorded predictions."""
    try:
        items: list[GroundTruthLabelInput] = []
        if file is not None:
            if not file.is_file():
                raise ModelShipError(f"Label file not found: {file}")
            raw_text = file.read_text(encoding="utf-8").strip()
            if raw_text.startswith("["):
                loaded = json.loads(raw_text)
                if not isinstance(loaded, list):
                    raise ModelShipError("Label JSON file must contain a JSON array.")
                items = [GroundTruthLabelInput.model_validate(entry) for entry in loaded]
            else:
                for line in raw_text.splitlines():
                    stripped = line.strip()
                    if stripped:
                        items.append(GroundTruthLabelInput.model_validate(json.loads(stripped)))
        elif prediction_id is not None and label is not None:
            items = [
                GroundTruthLabelInput(
                    prediction_id=prediction_id,
                    sample_index=sample_index,
                    true_label=_parse_cli_label_value(label, as_string=as_string),
                    label_source=source,
                )
            ]
        else:
            raise ModelShipError("Provide either (--prediction-id and --label) or --file.")

        recorded = ingest_ground_truth_labels(
            items,
            database_url=database_url,
            skip_duplicates=skip_duplicates,
        )
    except (ModelShipError, ValueError, OSError) as exc:
        typer.echo(f"Failed adding ground-truth labels: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(
            json.dumps([r.model_dump(mode="python") for r in recorded], indent=2, sort_keys=True)
        )
    else:
        typer.echo(f"Recorded {len(recorded)} ground-truth label(s).")


@monitor_app.command("evaluate")
def monitor_evaluate_cmd(
    deployment_id: Annotated[
        str,
        typer.Argument(help="Deployment ID to evaluate from delayed labels."),
    ],
    task: Annotated[
        str | None,
        typer.Option("--task", help="Optional task override (classification, regression, etc.)."),
    ] = None,
    min_samples: Annotated[
        int,
        typer.Option("--min-samples", help="Minimum matched labeled predictions required."),
    ] = 10,
    database_url: Annotated[
        str | None,
        typer.Option("--database-url", help="Target SQLAlchemy/PostgreSQL database URL."),
    ] = None,
    persist: Annotated[
        bool,
        typer.Option("--persist/--no-persist", help="Persist performance evaluation result in DB."),
    ] = True,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print PerformanceEvaluationResult JSON."),
    ] = False,
) -> None:
    """Evaluate delayed model performance over recorded predictions and labels."""
    try:
        res = evaluate_deployment_performance(
            deployment_id,
            database_url=database_url,
            task=task,
            min_samples=min_samples,
            persist=persist,
        )
    except (ModelShipError, ValueError) as exc:
        typer.echo(f"Performance evaluation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(res.model_dump(mode="python"), indent=2, sort_keys=True))
    else:
        typer.echo(
            f"Evaluation [{res.deployment_id}] ({res.task}): status={res.status} | "
            f"matched={res.matched_prediction_count}/{res.labeled_count}"
        )
        for k, v in sorted(res.metrics.items()):
            typer.echo(f"  {k}: {v}")
        for w in res.warnings:
            typer.echo(f"  Warning: {w}")

    if res.status != "OK":
        raise typer.Exit(code=1)
