/* eslint-disable */
import { useMemo } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight, RefreshCw } from "lucide-react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import { formatTimestamp, readField, useBackendCollection } from "@/hooks/useBackendCollection";
import {
  ApiErrorBanner,
  EmptyWorkspaceState,
  StatusBadge,
  TableSkeleton,
} from "@/components/console/console-ui";
import type { GenericRecord, OpenApiOperation } from "@/types/console";

export const OverviewPage = () => {
  const {
    config,
    capabilities,
    health,
    notices,
    session,
    permissions,
    availableEnvironments,
    selectedEnvironment,
    refetchHealth,
    refetchSpec,
  } = useConsoleEnvironment();

  const experimentsQ = useBackendCollection(
    "experiments",
    capabilities.bindings.experiments.list ?? capabilities.bindings.runs.list,
  );
  const modelsQ = useBackendCollection("models", capabilities.bindings.models.list);
  const candidatesQ = useBackendCollection("candidates", capabilities.bindings.candidates.list);
  const releasesQ = useBackendCollection("releases", capabilities.bindings.releases.list);
  const deploymentsQ = useBackendCollection(
    "deployments",
    capabilities.bindings.deployments.list,
    selectedEnvironment !== "all" ? { environment: selectedEnvironment } : undefined,
  );
  const targetMonitoringDeploymentId = (() => {
    const items = deploymentsQ.data?.items ?? [];
    const active = items.find((d) => String(d.status ?? "").toUpperCase() === "ACTIVE");
    const chosen = active ?? items[0];
    return chosen?.deployment_id ? String(chosen.deployment_id) : undefined;
  })();
  const monitoringOp = targetMonitoringDeploymentId
    ? (capabilities.bindings.monitoring.list ?? capabilities.bindings.monitoring.actions.drift)
    : undefined;
  const monitoringQ = useBackendCollection(
    "monitoring",
    monitoringOp,
    targetMonitoringDeploymentId ? { deployment_id: targetMonitoringDeploymentId } : undefined,
  );
  const alertsQ = useBackendCollection("alerts", capabilities.bindings.alerts.list);

  const countOrPlaceholder = (
    op: OpenApiOperation | undefined,
    total: number | undefined,
    loading: boolean,
  ) => {
    if (!config.baseUrl || !op) return "—";
    if (loading) return "…";
    return typeof total === "number" ? String(total) : "—";
  };

  const pendingCandidatesCount = (() => {
    if (!config.baseUrl || !capabilities.bindings.candidates.list) return "—";
    if (candidatesQ.isLoading) return "…";
    const items = candidatesQ.data?.items ?? [];
    const awaiting = items.filter((c) =>
      /pending|awaiting|unverified/i.test(
        readField(c, "verification_status", "status", "gate_status"),
      ),
    );
    return String(awaiting.length);
  })();

  const deploymentItems = useMemo(() => {
    const raw = deploymentsQ.data?.items ?? [];
    if (selectedEnvironment === "all") return raw;
    return raw.filter(
      (d) =>
        readField(d, "environment", "env", "target_environment").toLowerCase() ===
        selectedEnvironment.toLowerCase(),
    );
  }, [deploymentsQ.data?.items, selectedEnvironment]);

  const activeDeploymentsCount = (() => {
    if (!config.baseUrl || !capabilities.bindings.deployments.list) return "—";
    if (deploymentsQ.isLoading) return "…";
    const active = deploymentItems.filter((d) =>
      /running|active|healthy|serving/i.test(readField(d, "state", "status", "deployment_state")),
    );
    return String(active.length);
  })();

  const openAlertsCount = (() => {
    if (!config.baseUrl || !capabilities.bindings.alerts.list) return "—";
    if (alertsQ.isLoading) return "…";
    const items = alertsQ.data?.items ?? [];
    const open = items.filter(
      (a) => !/resolved|closed|dismissed/i.test(readField(a, "status", "resolution_status")),
    );
    return String(open.length);
  })();

  const keyMetrics = [
    {
      label: "Experiments",
      value: countOrPlaceholder(
        capabilities.bindings.experiments.list ?? capabilities.bindings.runs.list,
        experimentsQ.data?.total,
        experimentsQ.isLoading,
      ),
      supported: Boolean(capabilities.bindings.experiments.list ?? capabilities.bindings.runs.list),
      to: "/console/experiments",
    },
    {
      label: "Registered Models",
      value: countOrPlaceholder(
        capabilities.bindings.models.list,
        modelsQ.data?.total,
        modelsQ.isLoading,
      ),
      supported: Boolean(capabilities.bindings.models.list),
      to: "/console/models",
    },
    {
      label: "Candidates Awaiting Evaluation",
      value: pendingCandidatesCount,
      supported: Boolean(capabilities.bindings.candidates.list),
      to: "/console/candidates",
    },
    {
      label: "Releases",
      value: countOrPlaceholder(
        capabilities.bindings.releases.list,
        releasesQ.data?.total,
        releasesQ.isLoading,
      ),
      supported: Boolean(capabilities.bindings.releases.list),
      to: "/console/releases",
    },
    {
      label: "Active Deployments",
      value: activeDeploymentsCount,
      supported: Boolean(capabilities.bindings.deployments.list),
      to: "/console/deployments",
    },
    {
      label: "Open Alerts",
      value: openAlertsCount,
      supported: Boolean(capabilities.bindings.alerts.list),
      to: "/console/alerts",
    },
  ];

  // Combine live recent experiments, releases, deployments, and alerts chronologically
  const recentBackendActivity = useMemo(() => {
    const entries: Array<{
      id: string;
      kind: string;
      title: string;
      detail: string;
      status: string;
      ts: string;
      to: string;
    }> = [];

    for (const r of (experimentsQ.data?.items ?? []).slice(0, 4)) {
      entries.push({
        id: `exp-${readField(r, "id", "experiment_id", "run_id")}`,
        kind: "Experiment",
        title: readField(r, "name", "experiment_name", "run_id", "id"),
        detail: readField(r, "architecture", "model_name", "status"),
        status: readField(r, "status", "state"),
        ts: String(r.created_at ?? r.createdAt ?? ""),
        to: "/console/experiments",
      });
    }
    for (const r of (releasesQ.data?.items ?? []).slice(0, 4)) {
      entries.push({
        id: `rel-${readField(r, "id", "release_id")}`,
        kind: "Release",
        title: `${readField(r, "model_name", "model_id", "id")} · ${readField(r, "version")}`,
        detail: readField(r, "release_id", "id"),
        status: readField(r, "state", "release_state", "status"),
        ts: String(r.created_at ?? r.createdAt ?? ""),
        to: "/console/releases",
      });
    }
    for (const d of deploymentItems.slice(0, 4)) {
      entries.push({
        id: `dep-${readField(d, "id", "deployment_id")}`,
        kind: "Deployment",
        title: readField(d, "name", "deployment_id", "id"),
        detail: `Env: ${readField(d, "environment", "env")}`,
        status: readField(d, "state", "deployment_state", "status"),
        ts: String(d.created_at ?? d.updated_at ?? ""),
        to: "/console/deployments",
      });
    }
    for (const a of (alertsQ.data?.items ?? []).slice(0, 4)) {
      entries.push({
        id: `alt-${readField(a, "id", "alert_id")}`,
        kind: "Alert",
        title: readField(a, "title", "alert_type", "message", "id"),
        detail: `Deployment ${readField(a, "deployment_id")}`,
        status: readField(a, "severity", "status"),
        ts: String(a.created_at ?? a.createdAt ?? ""),
        to: "/console/alerts",
      });
    }

    return entries
      .sort((a, b) => (b.ts || "").localeCompare(a.ts || ""))
      .slice(0, 8);
  }, [experimentsQ.data?.items, releasesQ.data?.items, deploymentItems, alertsQ.data?.items]);

  const discoveredEnvironments = useMemo(() => {
    if (availableEnvironments.length > 0) return availableEnvironments;
    const fromDeployments = deploymentItems
      .map((d) => readField(d, "environment", "env", "target_environment"))
      .filter((v) => v && v !== "—");
    return Array.from(new Set(fromDeployments));
  }, [availableEnvironments, deploymentItems]);

  const monitoringSeries = useMemo(() => {
    const items = monitoringQ.data?.items ?? [];
    if (items.length === 0) return [];
    const hasNumeric = items.some((pt) =>
      Object.values(pt).some((v) => typeof v === "number"),
    );
    return hasNumeric ? items : [];
  }, [monitoringQ.data?.items]);

  const emptyStateDefinitions = [
    {
      key: "experiments",
      title: "No experiments",
      isEmpty:
        Boolean(config.baseUrl && (capabilities.bindings.experiments.list || capabilities.bindings.runs.list)) &&
        !experimentsQ.isLoading &&
        (experimentsQ.data?.items.length ?? 0) === 0,
      supported: capabilities.sections.experiments.supported,
      guidance:
        "Train with PyTorch, TensorFlow, or scikit-learn and submit tracked runs via `modelship run log`.",
      to: "/console/experiments",
      actionLabel: "View Experiments",
    },
    {
      key: "models",
      title: "No registered models",
      isEmpty:
        Boolean(config.baseUrl && capabilities.bindings.models.list) &&
        !modelsQ.isLoading &&
        (modelsQ.data?.items.length ?? 0) === 0,
      supported: capabilities.sections.models.supported,
      guidance:
        "Register verified artifacts in the Control Plane catalog using `modelship model register`.",
      to: "/console/models",
      actionLabel: "View Models",
    },
    {
      key: "releases",
      title: "No releases",
      isEmpty:
        Boolean(config.baseUrl && capabilities.bindings.releases.list) &&
        !releasesQ.isLoading &&
        (releasesQ.data?.items.length ?? 0) === 0,
      supported: capabilities.sections.releases.supported,
      guidance:
        "Create and sign an immutable release from a verified candidate (`modelship release create`).",
      to: "/console/releases",
      actionLabel: "View Releases",
    },
    {
      key: "deployments",
      title: "No deployments",
      isEmpty:
        Boolean(config.baseUrl && capabilities.bindings.deployments.list) &&
        !deploymentsQ.isLoading &&
        deploymentItems.length === 0,
      supported: capabilities.sections.deployments.supported,
      guidance:
        "Export an ONNX package from a signed release and start an active serving target.",
      to: "/console/deployments",
      actionLabel: "View Deployments",
    },
    {
      key: "alerts",
      title: "No alerts",
      isEmpty:
        Boolean(config.baseUrl && capabilities.bindings.alerts.list) &&
        !alertsQ.isLoading &&
        (alertsQ.data?.items.length ?? 0) === 0,
      supported: capabilities.sections.alerts.supported,
      guidance:
        "No open latency, error-rate, or feature drift alerts are active across your deployments.",
      to: "/console/alerts",
      actionLabel: "View Alerts",
    },
  ];

  const activeEmptyStates = emptyStateDefinitions.filter((e) => e.isEmpty);

  return (
    <div className="space-y-6">
      {/* 1. Welcome Section */}
      <section className="console-panel border border-solid border-white/16 p-5 ipad:p-6">
        <div className="flex flex-col gap-5 desktop-sm:flex-row desktop-sm:items-end desktop-sm:justify-between">
          <div className="min-w-0 space-y-2">
            <div className="flex flex-wrap items-center gap-2.5">
              <span className="font-geist-mono text-[11px] tracking-[0.06em] uppercase text-cyan-300">
                Workspace
              </span>
              <StatusBadge value={health.status} />
              {selectedEnvironment !== "all" && (
                <span className="border border-solid border-cyan-400/40 bg-cyan-500/10 px-2 py-0.5 font-geist-mono text-[11px] text-cyan-200">
                  env: {selectedEnvironment}
                </span>
              )}
            </div>

            <h1 className="font-gemunu text-[30px] leading-[34px] font-medium tracking-[-0.02em] text-white ipad:text-[34px] ipad:leading-[38px]">
              {capabilities.apiTitle ?? "ModelShip Control Plane"}
            </h1>

            <p className="max-w-[70ch] font-geist text-[13.5px] leading-[20px] text-white/65">
              {config.baseUrl
                ? `Connected workspace tracking experiments, candidate verification, immutable releases, deployments, and drift telemetry${session ? ` as ${permissions.role}` : ""}.`
                : "Connect your ModelShip Control Plane REST API to populate live workspace metrics, deployments, monitoring telemetry, and authenticated release controls."}
            </p>

            <p className="font-geist-mono text-[11px] tabular-nums text-white/45">
              Last probe: {health.checkedAt}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 shrink-0">
            <Link
              to="/console/settings"
              className="inline-flex h-[40px] items-center justify-center border border-solid border-white/25 px-4 font-geist text-[13px] font-medium text-white hover:border-cyan-400/60 whitespace-nowrap"
            >
              API Settings
            </Link>
            {capabilities.sections["api-docs"].supported && (
              <Link
                to="/console/api-reference"
                className="inline-flex h-[40px] items-center justify-center border border-solid border-white/25 px-4 font-geist text-[13px] font-medium text-white hover:border-cyan-400/60 whitespace-nowrap"
              >
                API Reference
              </Link>
            )}
            {capabilities.sections.playground.supported && (
              <Link
                to="/console/playground"
                className="inline-flex h-[40px] items-center justify-center border border-solid border-cyan-400/50 bg-cyan-500/[0.12] px-4 font-geist text-[13px] font-medium text-cyan-100 hover:bg-cyan-500/[0.2] whitespace-nowrap"
              >
                Open Playground
              </Link>
            )}
            {config.baseUrl && (
              <button
                type="button"
                onClick={() => {
                  refetchHealth();
                  refetchSpec();
                }}
                className="inline-flex h-[40px] cursor-pointer items-center gap-2 border border-solid border-cyan-400/60 bg-cyan-400 px-4 font-geist text-[13px] font-medium text-[#111418] hover:opacity-90 whitespace-nowrap"
              >
                <RefreshCw className="size-3.5" aria-hidden="true" />
                <span>Refresh All</span>
              </button>
            )}
          </div>
        </div>
      </section>

      {!config.baseUrl && (
        <EmptyWorkspaceState
          title="Control Plane API not yet connected"
          description="ModelShip Console displays only live data retrieved from your Control Plane REST API and never invents counts or simulated runs. Configure your endpoint in Settings to activate telemetry and auth."
          cliHint="modelship api serve --host 0.0.0.0 --port 8000"
          action={
            <Link
              to="/console/settings"
              className="inline-flex h-[40px] items-center justify-center border border-solid border-cyan-400/60 bg-cyan-400 px-4 font-geist text-[13px] font-medium text-[#111418] hover:opacity-90 whitespace-nowrap"
            >
              Configure Control Plane URL
            </Link>
          }
        />
      )}

      {/* 2. Key Metrics Strip (6 core metrics) */}
      <div className="console-panel grid grid-cols-2 border-t border-l border-solid border-white/16 ipad:grid-cols-3 desktop-sm:grid-cols-6">
        {keyMetrics.map((m) => (
          <Link
            key={m.label}
            to={m.to}
            className="console-metric-cell flex flex-col justify-between border-r border-b border-solid border-white/16 p-4 transition-colors hover:bg-white/[0.04]"
          >
            <span className="font-geist text-[12px] leading-[16px] text-white/60">{m.label}</span>
            <div className="mt-3 flex items-baseline justify-between gap-2">
              <span className="font-geist-mono text-[24px] leading-none font-medium tabular-nums text-white">
                {m.value}
              </span>
              <span className="font-geist-mono text-[10px] text-white/40">
                {!config.baseUrl ? "Not connected" : m.supported ? "Live" : "Unavailable"}
              </span>
            </div>
          </Link>
        ))}
      </div>

      {/* 3. Deployment Overview & Monitoring Summary */}
      <div className="grid grid-cols-1 gap-4 desktop-sm:grid-cols-2">
        {/* Deployment Overview */}
        <section className="console-panel flex flex-col border border-solid border-white/16">
          <div className="flex items-center justify-between border-b border-solid border-white/14 px-4 py-3">
            <h2 className="font-gemunu text-[19px] font-medium text-white">Deployment Overview</h2>
            <Link
              to="/console/deployments"
              className="inline-flex items-center gap-1 font-geist text-[12px] text-cyan-300/85 hover:text-cyan-200 whitespace-nowrap"
            >
              <span>Deployments</span>
              <ArrowUpRight className="size-3.5" aria-hidden="true" />
            </Link>
          </div>

          <div className="flex-1 space-y-4 p-4">
            {!config.baseUrl || !capabilities.bindings.deployments.list ? (
              <p className="font-geist text-[12.5px] leading-[19px] text-white/55">
                {!config.baseUrl
                  ? "Connect a Control Plane API in Settings to inspect environments and active deployments."
                  : "Deployments endpoint (GET /deployments) is not exposed in the connected OpenAPI spec."}
              </p>
            ) : deploymentsQ.error ? (
              <ApiErrorBanner error={deploymentsQ.error} onRetry={() => deploymentsQ.refetch()} />
            ) : deploymentsQ.isLoading ? (
              <TableSkeleton rows={3} />
            ) : (
              <>
                <div className="flex flex-wrap items-center gap-2 border-b border-solid border-white/10 pb-3">
                  <span className="font-geist text-[11.5px] text-white/50">Environments:</span>
                  {discoveredEnvironments.length === 0 ? (
                    <span className="font-geist-mono text-[11.5px] text-white/45">
                      None reported by backend
                    </span>
                  ) : (
                    discoveredEnvironments.map((env) => (
                      <span
                        key={env}
                        className="border border-solid border-white/16 bg-white/[0.04] px-2 py-0.5 font-geist-mono text-[11px] text-white/85"
                      >
                        {env}
                      </span>
                    ))
                  )}
                </div>

                {deploymentItems.length === 0 ? (
                  <p className="font-geist text-[12.5px] leading-[19px] text-white/55">
                    No active deployments recorded. Package a signed release and deploy to staging or production.
                  </p>
                ) : (
                  <ul className="divide-y divide-white/10">
                    {deploymentItems.slice(0, 5).map((d, idx) => (
                      <li
                        key={readField(d, "id", "deployment_id") + idx}
                        className="flex items-center justify-between gap-3 py-2.5 first:pt-0 last:pb-0"
                      >
                        <div className="min-w-0">
                          <div className="truncate font-geist text-[13px] font-medium text-white">
                            {readField(d, "name", "deployment_id", "id")}
                          </div>
                          <div className="truncate font-geist-mono text-[11px] text-white/50">
                            {readField(d, "environment", "env")} · Release{" "}
                            {readField(d, "release_version", "release_id", "version")}
                          </div>
                        </div>
                        <StatusBadge
                          value={readField(d, "state", "deployment_state", "status")}
                        />
                      </li>
                    ))}
                  </ul>
                )}
              </>
            )}
          </div>
        </section>

        {/* Monitoring Summary */}
        <section className="console-panel flex flex-col border border-solid border-white/16">
          <div className="flex items-center justify-between border-b border-solid border-white/14 px-4 py-3">
            <h2 className="font-gemunu text-[19px] font-medium text-white">Monitoring Summary</h2>
            <Link
              to="/console/monitoring"
              className="inline-flex items-center gap-1 font-geist text-[12px] text-cyan-300/85 hover:text-cyan-200 whitespace-nowrap"
            >
              <span>Monitoring</span>
              <ArrowUpRight className="size-3.5" aria-hidden="true" />
            </Link>
          </div>

          <div className="flex-1 space-y-4 p-4">
            <div className="grid grid-cols-3 gap-2 border border-solid border-white/12 bg-[#141414]/80 p-3">
              <div>
                <span className="block font-geist text-[11px] text-white/45">API Health</span>
                <span className="mt-1 inline-block">
                  <StatusBadge value={health.status} />
                </span>
              </div>
              <div>
                <span className="block font-geist text-[11px] text-white/45">Probe Latency</span>
                <span className="mt-1 block font-geist-mono text-[13px] tabular-nums text-white">
                  {health.latencyMs !== undefined ? `${health.latencyMs} ms` : "—"}
                </span>
              </div>
              <div>
                <span className="block font-geist text-[11px] text-white/45">Open Alerts</span>
                <span className="mt-1 block font-geist-mono text-[13px] tabular-nums text-white">
                  {openAlertsCount}
                </span>
              </div>
            </div>

            {!config.baseUrl ||
            !(capabilities.bindings.monitoring.list || capabilities.bindings.monitoring.actions.drift) ? (
              <p className="font-geist text-[12.5px] leading-[19px] text-white/55">
                {!config.baseUrl
                  ? "Connect a Control Plane API in Settings to stream real monitoring metrics and drift summaries."
                  : "Monitoring telemetry endpoint is not exposed in the connected backend OpenAPI spec."}
              </p>
            ) : monitoringQ.error ? (
              <ApiErrorBanner error={monitoringQ.error} onRetry={() => monitoringQ.refetch()} />
            ) : monitoringQ.isLoading ? (
              <TableSkeleton rows={3} />
            ) : monitoringSeries.length > 0 ? (
              <div className="h-[170px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={monitoringSeries}>
                    <CartesianGrid stroke="rgba(255,255,255,0.08)" vertical={false} />
                    <XAxis
                      dataKey={
                        (["timestamp", "time", "date", "bucket"].find(
                          (k) => k in monitoringSeries[0],
                        ) ??
                          Object.keys(monitoringSeries[0]).find(
                            (k) => typeof monitoringSeries[0][k] === "string",
                          )) ||
                        "timestamp"
                      }
                      stroke="rgba(255,255,255,0.45)"
                      tick={{ fontSize: 10, fill: "rgba(255,255,255,0.5)" }}
                    />
                    <YAxis
                      stroke="rgba(255,255,255,0.45)"
                      tick={{ fontSize: 10, fill: "rgba(255,255,255,0.5)" }}
                    />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: "#141414",
                        border: "1px solid rgba(34,211,238,0.35)",
                        color: "#ffffff",
                        fontSize: "12px",
                      }}
                    />
                    {Object.keys(monitoringSeries[0])
                      .filter((k) => typeof monitoringSeries[0][k] === "number")
                      .slice(0, 2)
                      .map((metricKey, idx) => (
                        <Line
                          key={metricKey}
                          type="monotone"
                          dataKey={metricKey}
                          stroke={idx === 0 ? "#22d3ee" : "#d4d4d4"}
                          strokeWidth={1.75}
                          dot={false}
                        />
                      ))}
                  </LineChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <p className="font-geist text-[12.5px] leading-[19px] text-white/55">
                No time-series metric points or drift reports recorded yet by the Control Plane.
              </p>
            )}
          </div>
        </section>
      </div>

      {/* 4. Recent Activity (Real API records + Session operations) */}
      <section className="console-panel border border-solid border-white/16">
        <div className="flex items-center justify-between border-b border-solid border-white/14 px-4 py-3">
          <h2 className="font-gemunu text-[19px] font-medium text-white">Recent Activity</h2>
          <span className="font-geist-mono text-[11px] text-white/45">
            Live backend records &amp; session events
          </span>
        </div>

        <div className="p-4">
          {recentBackendActivity.length === 0 && notices.length === 0 ? (
            <p className="font-geist text-[12.5px] leading-[19px] text-white/55">
              {config.baseUrl
                ? "No recent experiments, releases, deployments, or alerts returned by the Control Plane yet."
                : "No recent activity yet. Connect your Control Plane API in Settings to observe live lifecycle activity."}
            </p>
          ) : (
            <ul className="divide-y divide-white/10">
              {recentBackendActivity.map((item) => (
                <li
                  key={item.id}
                  className="flex flex-col gap-1.5 py-2.5 first:pt-0 last:pb-0 ipad:flex-row ipad:items-center ipad:justify-between"
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    <span className="shrink-0 border border-solid border-white/16 px-1.5 py-0.5 font-geist-mono text-[10px] text-cyan-300">
                      {item.kind}
                    </span>
                    <Link
                      to={item.to}
                      className="truncate font-geist text-[13px] font-medium text-white hover:text-cyan-200"
                    >
                      {item.title}
                    </Link>
                    <span className="hidden truncate font-geist-mono text-[11px] text-white/50 desktop-sm:inline">
                      {item.detail}
                    </span>
                  </div>
                  <div className="flex shrink-0 items-center gap-2.5">
                    {item.status && item.status !== "—" && <StatusBadge value={item.status} />}
                    {item.ts && (
                      <span className="font-geist-mono text-[11px] tabular-nums text-white/45">
                        {formatTimestamp(item.ts)}
                      </span>
                    )}
                  </div>
                </li>
              ))}

              {notices.slice(0, 5).map((n) => (
                <li
                  key={n.id}
                  className="flex flex-col gap-1 py-2.5 first:pt-0 last:pb-0 ipad:flex-row ipad:items-center ipad:justify-between"
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    <span className="shrink-0 border border-solid border-white/16 px-1.5 py-0.5 font-geist-mono text-[10px] text-white/60">
                      Session
                    </span>
                    <span className="font-geist text-[13px] font-medium text-white">{n.title}</span>
                    <span className="truncate font-geist text-[12px] text-white/60">
                      {n.detail}
                    </span>
                  </div>
                  <span className="font-geist-mono text-[11px] tabular-nums text-white/45">
                    {formatTimestamp(n.timestamp)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>

      {/* 5. Empty States Guidance */}
      <section className="console-panel border border-solid border-white/16">
        <div className="flex items-center justify-between border-b border-solid border-white/14 px-4 py-3">
          <h2 className="font-gemunu text-[19px] font-medium text-white">
            Workspace Resource Readiness
          </h2>
          <span className="font-geist-mono text-[11px] text-white/45">
            {activeEmptyStates.length > 0
              ? `${activeEmptyStates.length} empty collections`
              : config.baseUrl
                ? "Contract status"
                : "Awaiting API connection"}
          </span>
        </div>

        <div className="grid grid-cols-1 divide-y divide-white/10 desktop-sm:grid-cols-5 desktop-sm:divide-x desktop-sm:divide-y-0">
          {(activeEmptyStates.length > 0 ? activeEmptyStates : []).map((item) => (
            <div key={item.key} className="flex flex-col justify-between p-4">
              <div>
                <div className="flex items-center justify-between gap-2">
                  <h3 className="font-geist text-[13px] font-medium text-white">{item.title}</h3>
                </div>
                <p className="mt-1.5 font-geist text-[12px] leading-[18px] text-white/55">
                  {item.guidance}
                </p>
              </div>
              <div className="mt-3 pt-2">
                {item.supported ? (
                  <Link
                    to={item.to}
                    className="inline-flex items-center gap-1 font-geist text-[12px] font-medium text-cyan-300 hover:text-cyan-200"
                  >
                    <span>{item.actionLabel}</span>
                    <ArrowUpRight className="size-3.5" aria-hidden="true" />
                  </Link>
                ) : (
                  <span className="font-geist-mono text-[10.5px] text-white/40">
                    Endpoint not exposed
                  </span>
                )}
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
};
