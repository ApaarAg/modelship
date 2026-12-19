/* eslint-disable */
import { useMemo } from "react";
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
  EndpointGapState,
  JsonViewer,
  PageHeader,
  StatusBadge,
  TableSkeleton,
} from "@/components/console/console-ui";
import type { GenericRecord } from "@/types/console";

const extractSeries = (raw: unknown): Array<Record<string, unknown>> => {
  if (!raw || typeof raw !== "object") return [];
  const candidate = Array.isArray(raw)
    ? raw
    : (raw as Record<string, unknown>).timeseries ??
      (raw as Record<string, unknown>).series ??
      (raw as Record<string, unknown>).points ??
      (raw as Record<string, unknown>).items;
  if (!Array.isArray(candidate) || candidate.length === 0) return [];
  const hasNumeric = candidate.some(
    (item) =>
      item &&
      typeof item === "object" &&
      Object.values(item as Record<string, unknown>).some((v) => typeof v === "number"),
  );
  return hasNumeric ? (candidate as Array<Record<string, unknown>>) : [];
};

export const MonitoringPage = () => {
  const { config, capabilities } = useConsoleEnvironment();
  const metricsOp = capabilities.bindings.monitoring.list;
  const driftOp = capabilities.bindings.monitoring.actions.drift;
  const perfOp = capabilities.bindings.monitoring.actions.performance;
  const deploymentsOp = capabilities.bindings.deployments.list;
  const alertsOp = capabilities.bindings.alerts.list;

  const deploymentsQ = useBackendCollection("deployments", deploymentsOp);
  const targetDeploymentId = useMemo(() => {
    const items = deploymentsQ.data?.items ?? [];
    const active = items.find((d) => String(d.status ?? "").toUpperCase() === "ACTIVE");
    const chosen = active ?? items[0];
    return chosen?.deployment_id ? String(chosen.deployment_id) : undefined;
  }, [deploymentsQ.data?.items]);

  const metricsQ = useBackendCollection(
    "monitoring",
    metricsOp,
    targetDeploymentId ? { deployment_id: targetDeploymentId } : undefined,
  );
  const driftQ = useBackendCollection(
    "monitoring-drift",
    targetDeploymentId ? driftOp : undefined,
    targetDeploymentId ? { deployment_id: targetDeploymentId } : undefined,
  );
  const perfQ = useBackendCollection(
    "monitoring-perf",
    targetDeploymentId ? perfOp : undefined,
    targetDeploymentId ? { deployment_id: targetDeploymentId } : undefined,
  );
  const alertsQ = useBackendCollection("alerts", alertsOp);

  const series = useMemo(() => extractSeries(metricsQ.data?.raw), [metricsQ.data?.raw]);
  const lastUpdated =
    metricsQ.data?.fetchedAt ?? driftQ.data?.fetchedAt ?? deploymentsQ.data?.fetchedAt;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Monitoring"
        description="Observe real prediction volume, latency, data drift, evaluation performance, and deployment health returned by Control Plane telemetry endpoints."
        lastUpdated={lastUpdated ? formatTimestamp(lastUpdated) : undefined}
      />

      {!capabilities.sections.monitoring.supported ? (
        <EndpointGapState
          featureName="Monitoring"
          reason={capabilities.sections.monitoring.reason}
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <div className="space-y-4">
          <ApiErrorBanner
            error={
              metricsQ.error ??
              driftQ.error ??
              perfQ.error ??
              deploymentsQ.error ??
              alertsQ.error
            }
            onRetry={() => {
              if (metricsQ.error) metricsQ.refetch();
              if (driftQ.error) driftQ.refetch();
              if (perfQ.error) perfQ.refetch();
              if (deploymentsQ.error) deploymentsQ.refetch();
              if (alertsQ.error) alertsQ.refetch();
            }}
          />

          {/* Panel 1: Prediction Metrics + Chart when time-series exists */}
          <section className="console-panel border border-solid border-white/16 p-5">
            <h2 className="font-gemunu text-[21px] font-medium text-white">Prediction Metrics</h2>
            {metricsQ.isLoading ? (
              <div className="mt-3">
                <TableSkeleton rows={3} />
              </div>
            ) : series.length > 0 ? (
              <div className="mt-4 h-[260px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={series}>
                    <CartesianGrid stroke="rgba(255,255,255,0.08)" vertical={false} />
                    <XAxis
                      dataKey={
                        (["timestamp", "time", "date", "bucket"].find((k) => k in series[0]) ??
                          Object.keys(series[0]).find((k) => typeof series[0][k] === "string")) ||
                        "timestamp"
                      }
                      stroke="rgba(255,255,255,0.45)"
                      tick={{ fontSize: 11, fill: "rgba(255,255,255,0.55)" }}
                    />
                    <YAxis
                      stroke="rgba(255,255,255,0.45)"
                      tick={{ fontSize: 11, fill: "rgba(255,255,255,0.55)" }}
                    />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: "#141414",
                        border: "1px solid rgba(255,255,255,0.22)",
                        color: "#ffffff",
                        fontSize: "12px",
                      }}
                    />
                    {Object.keys(series[0])
                      .filter((k) => typeof series[0][k] === "number")
                      .slice(0, 3)
                      .map((metricKey, idx) => (
                        <Line
                          key={metricKey}
                          type="monotone"
                          dataKey={metricKey}
                          stroke={idx === 0 ? "#22d3ee" : idx === 1 ? "#67e8f9" : "#a1a1aa"}
                          strokeWidth={1.75}
                          dot={false}
                        />
                      ))}
                  </LineChart>
                </ResponsiveContainer>
              </div>
            ) : metricsQ.data?.raw ? (
              <div className="mt-3">
                <JsonViewer title="Telemetry Summary" value={metricsQ.data.raw} />
              </div>
            ) : (
              <p className="mt-2 font-geist text-[13px] text-white/55">
                No time-series or summary metric points returned yet.
              </p>
            )}
          </section>

          {/* Panel 2 & 3: Drift Reports & Performance Evaluation */}
          <div className="grid grid-cols-1 gap-4 desktop-sm:grid-cols-2">
            <section className="console-panel border border-solid border-white/16 p-5">
              <h2 className="font-gemunu text-[21px] font-medium text-white">Drift Reports</h2>
              {!driftOp ? (
                <p className="mt-2 font-geist text-[13px] text-white/50">
                  Drift report endpoint not exposed in OpenAPI specification.
                </p>
              ) : driftQ.isLoading ? (
                <TableSkeleton rows={3} />
              ) : (driftQ.data?.items ?? []).length === 0 && !driftQ.data?.raw ? (
                <p className="mt-2 font-geist text-[13px] text-white/55">No drift reports available.</p>
              ) : (
                <div className="mt-3">
                  <JsonViewer value={driftQ.data?.raw ?? driftQ.data?.items} />
                </div>
              )}
            </section>

            <section className="console-panel border border-solid border-white/16 p-5">
              <h2 className="font-gemunu text-[21px] font-medium text-white">
                Performance Evaluation
              </h2>
              {!perfOp ? (
                <p className="mt-2 font-geist text-[13px] text-white/50">
                  Performance evaluation endpoint not exposed in OpenAPI specification.
                </p>
              ) : perfQ.isLoading ? (
                <TableSkeleton rows={3} />
              ) : (perfQ.data?.items ?? []).length === 0 && !perfQ.data?.raw ? (
                <p className="mt-2 font-geist text-[13px] text-white/55">
                  No evaluation metrics returned.
                </p>
              ) : (
                <div className="mt-3">
                  <JsonViewer value={perfQ.data?.raw ?? perfQ.data?.items} />
                </div>
              )}
            </section>
          </div>

          {/* Panel 4 & 5: Deployment Health & Alerts */}
          <div className="grid grid-cols-1 gap-4 desktop-sm:grid-cols-2">
            <section className="console-panel border border-solid border-white/16 p-5">
              <h2 className="font-gemunu text-[21px] font-medium text-white">Deployment Health</h2>
              {!deploymentsOp ? (
                <p className="mt-2 font-geist text-[13px] text-white/50">
                  Deployments endpoint unavailable.
                </p>
              ) : (deploymentsQ.data?.items ?? []).length === 0 ? (
                <p className="mt-2 font-geist text-[13px] text-white/55">No active deployments.</p>
              ) : (
                <ul className="mt-3 divide-y divide-white/10">
                  {(deploymentsQ.data?.items ?? []).map((d: GenericRecord, i: number) => (
                    <li key={i} className="flex items-center justify-between py-2.5 text-[13px]">
                      <span className="font-geist-mono text-white">
                        {readField(d, "name", "id", "deployment_id")}
                      </span>
                      <StatusBadge value={readField(d, "health", "state", "status")} />
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section className="console-panel border border-solid border-white/16 p-5">
              <h2 className="font-gemunu text-[21px] font-medium text-white">Alerts</h2>
              {!alertsOp ? (
                <p className="mt-2 font-geist text-[13px] text-white/50">
                  Alerts endpoint unavailable.
                </p>
              ) : (alertsQ.data?.items ?? []).length === 0 ? (
                <p className="mt-2 font-geist text-[13px] text-white/55">No alerts recorded.</p>
              ) : (
                <ul className="mt-3 divide-y divide-white/10">
                  {(alertsQ.data?.items ?? []).slice(0, 6).map((a: GenericRecord, i: number) => (
                    <li key={i} className="flex items-center justify-between py-2.5 text-[13px]">
                      <span className="truncate font-geist text-white/85">
                        {readField(a, "title", "alert_type", "type", "message", "id")}
                      </span>
                      <StatusBadge value={readField(a, "severity", "status")} />
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        </div>
      )}
    </div>
  );
};
