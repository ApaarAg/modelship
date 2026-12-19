/* eslint-disable */
import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import {
  downloadBackendArtifact,
  formatTimestamp,
  readField,
  useBackendCollection,
  useBackendDetail,
} from "@/hooks/useBackendCollection";
import { EndpointGapState, PageHeader } from "@/components/console/console-ui";
import {
  ArtifactList,
  EmptyState,
  ErrorPanel,
  KeyValueTable,
  LoadingSkeleton,
  MetricCard,
  MetricChart,
  RunComparisonTable,
  StatusIndicator,
} from "@/components/console/workflow-ui";
import {
  computeRunComparison,
  extractMetricSeries,
  extractNumericMetrics,
  flattenParameters,
  normalizeArtifacts,
  supportsQueryParam,
} from "@/services/ml-workflow-helpers";
import type { GenericRecord } from "@/types/console";

type RunTabKey = "overview" | "parameters" | "metrics" | "artifacts" | "compare";

const computeDurationLabel = (startRaw: unknown, endRaw: unknown, explicitDuration: unknown): string => {
  if (typeof explicitDuration === "number" && Number.isFinite(explicitDuration)) {
    return `${explicitDuration.toFixed(1)}s`;
  }
  if (typeof explicitDuration === "string" && explicitDuration.trim()) {
    return explicitDuration;
  }
  if (typeof startRaw === "string" && typeof endRaw === "string") {
    const startMs = Date.parse(startRaw);
    const endMs = Date.parse(endRaw);
    if (!Number.isNaN(startMs) && !Number.isNaN(endMs) && endMs >= startMs) {
      const secs = Math.round((endMs - startMs) / 1000);
      if (secs < 60) return `${secs}s`;
      const mins = Math.floor(secs / 60);
      const rem = secs % 60;
      return `${mins}m ${rem}s`;
    }
  }
  return "—";
};

export const ExperimentRunDetailPage = () => {
  const { experimentId, runId } = useParams<{ experimentId: string; runId: string }>();
  const decodedExpId = experimentId ?? "";
  const decodedRunId = runId ?? "";

  const { config, capabilities, pushNotice } = useConsoleEnvironment();
  const [activeTab, setActiveTab] = useState<RunTabKey>("overview");
  const [selectedCompareIds, setSelectedCompareIds] = useState<string[]>([decodedRunId]);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const runDetailOp = capabilities.bindings.runs.detail;
  const runMetricsOp = capabilities.bindings.runs.actions.metrics;
  const runArtifactsOp = capabilities.bindings.runs.actions.artifacts;
  const downloadOp = capabilities.bindings.artifacts.actions.download;

  const nestedRunsOp = capabilities.bindings.experiments.actions.runs;
  const runsListOp = capabilities.bindings.runs.list;

  const pathParams = useMemo(
    () => ({ experiment_id: decodedExpId, run_id: decodedRunId, id: decodedRunId }),
    [decodedExpId, decodedRunId],
  );

  const runQuery = useBackendDetail("run-detail", runDetailOp, pathParams);
  const metricsSubQuery = useBackendDetail("run-metrics", runMetricsOp, pathParams);
  const artifactsSubQuery = useBackendDetail("run-artifacts", runArtifactsOp, pathParams);

  const nestedRunsQuery = useBackendDetail(
    "run-peer-nested",
    nestedRunsOp,
    decodedExpId ? { experiment_id: decodedExpId, id: decodedExpId } : undefined,
  );
  const expFilterParam = supportsQueryParam(runsListOp, "experiment_id", "experiment");
  const flatRunsQuery = useBackendCollection(
    `run-peer-flat-${decodedExpId}`,
    !nestedRunsOp ? runsListOp : undefined,
    expFilterParam && decodedExpId ? { [expFilterParam]: decodedExpId } : undefined,
  );

  const run = runQuery.data?.data ?? null;

  const peerRuns: GenericRecord[] = useMemo(() => {
    const nested = nestedRunsQuery.data?.data;
    let pool: GenericRecord[] = [];
    if (nested) {
      if (Array.isArray(nested)) pool = nested as GenericRecord[];
      else {
        const list = (nested as GenericRecord).items ?? (nested as GenericRecord).runs ?? (nested as GenericRecord).data;
        if (Array.isArray(list)) pool = list as GenericRecord[];
      }
    } else if (flatRunsQuery.data?.items) {
      pool = flatRunsQuery.data.items.filter((r) => {
        const ref = r.experiment_id ?? r.experiment;
        return ref === undefined || String(ref) === decodedExpId;
      });
    }
    if (run && !pool.some((p) => readField(p, "run_id", "id") === decodedRunId)) {
      return [run, ...pool];
    }
    return pool;
  }, [nestedRunsQuery.data?.data, flatRunsQuery.data?.items, decodedExpId, run, decodedRunId]);

  const parametersList = useMemo(() => {
    const flat = flattenParameters(
      run?.parameters ?? run?.params ?? run?.hyperparameters ?? run?.config,
    );
    return Object.entries(flat).map(([key, value]) => ({ key, value, mono: true }));
  }, [run]);

  const scalarMetrics = useMemo(() => {
    const sub = metricsSubQuery.data?.data as GenericRecord | undefined;
    return {
      ...extractNumericMetrics(run?.metrics),
      ...extractNumericMetrics(run?.training_metrics ?? run?.train_metrics),
      ...extractNumericMetrics(run?.validation_metrics ?? run?.val_metrics ?? run?.eval_metrics),
      ...extractNumericMetrics(sub?.metrics ?? sub),
    };
  }, [run, metricsSubQuery.data?.data]);

  const metricSeries = useMemo(() => {
    const subSeries = extractMetricSeries(metricsSubQuery.data?.data ?? undefined);
    if (subSeries.length > 0) return subSeries;
    return extractMetricSeries(run);
  }, [run, metricsSubQuery.data?.data]);

  const seriesKeys = useMemo(() => {
    if (metricSeries.length === 0) return [];
    const keys = new Set<string>();
    metricSeries.forEach((pt) => {
      Object.keys(pt).forEach((k) => {
        if (k !== "step" && typeof pt[k] === "number") keys.add(k);
      });
    });
    return Array.from(keys);
  }, [metricSeries]);

  const artifacts = useMemo(() => {
    const sub = artifactsSubQuery.data?.data;
    const rawList = Array.isArray(sub)
      ? sub
      : sub && typeof sub === "object" && Array.isArray((sub as GenericRecord).items)
        ? ((sub as GenericRecord).items as unknown[])
        : sub && typeof sub === "object" && Array.isArray((sub as GenericRecord).artifacts)
          ? ((sub as GenericRecord).artifacts as unknown[])
          : run?.artifacts;
    return normalizeArtifacts(rawList, Boolean(downloadOp));
  }, [artifactsSubQuery.data?.data, run?.artifacts, downloadOp]);

  const comparedRuns = useMemo(
    () => peerRuns.filter((r) => selectedCompareIds.includes(readField(r, "run_id", "id"))),
    [peerRuns, selectedCompareIds],
  );
  const comparison = useMemo(() => computeRunComparison(comparedRuns), [comparedRuns]);
  const comparisonChartData = useMemo(() => {
    return comparison.metricRows.slice(0, 8).map((row) => {
      const point: Record<string, number | string | undefined> = { metric: row.metric };
      for (const id of comparison.runIds) {
        point[id] = row.values[id];
      }
      return point;
    });
  }, [comparison]);

  const startRaw = run?.started_at ?? run?.start_time ?? run?.created_at ?? run?.createdAt;
  const endRaw = run?.finished_at ?? run?.ended_at ?? run?.end_time ?? run?.updated_at;
  const durationLabel = computeDurationLabel(startRaw, endRaw, run?.duration_seconds ?? run?.duration);

  const tabs: Array<{ key: RunTabKey; label: string }> = [
    { key: "overview", label: "Overview" },
    { key: "parameters", label: `Parameters (${parametersList.length})` },
    { key: "metrics", label: `Metrics (${Object.keys(scalarMetrics).length})` },
    { key: "artifacts", label: `Artifacts (${artifacts.length})` },
    { key: "compare", label: "Run Comparison" },
  ];

  return (
    <div className="space-y-6">
      <PageHeader
        title={`Run · ${decodedRunId}`}
        description={`Detailed inspection of parameters, metrics, artifacts, and cross-run comparison for experiment ${decodedExpId}.`}
        lastUpdated={runQuery.data?.fetchedAt}
        actions={
          <Link
            to={`/console/experiments/${encodeURIComponent(decodedExpId)}`}
            className="inline-flex h-[40px] items-center gap-2 border border-solid border-white/25 px-4 font-geist text-[13px] font-medium text-white hover:border-cyan-400/60 whitespace-nowrap"
          >
            <ArrowLeft className="size-4" aria-hidden="true" />
            <span>Back to Experiment</span>
          </Link>
        }
      />

      {!capabilities.sections.experiments.supported || !runDetailOp ? (
        <EndpointGapState
          featureName="Experiment Run Details"
          reason={
            !config.baseUrl
              ? capabilities.sections.experiments.reason
              : "Connected OpenAPI specification does not expose a run detail endpoint (GET /runs/{run_id} or GET /experiments/{id}/runs/{run_id})."
          }
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <>
          <ErrorPanel error={runQuery.error} onRetry={() => runQuery.refetch()} />

          {runQuery.isLoading ? (
            <LoadingSkeleton rows={6} />
          ) : !run ? (
            <EmptyState
              title="Run record not returned"
              description={`The Control Plane API did not return metadata for run ${decodedRunId}.`}
            />
          ) : (
            <>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 desktop-sm:grid-cols-4">
                <MetricCard label="Run ID" value={decodedRunId} accent />
                <MetricCard label="Status" value={readField(run, "status", "state")} />
                <MetricCard label="Duration" value={durationLabel} />
                <MetricCard
                  label="Architecture"
                  value={readField(run, "architecture", "model_architecture", "framework")}
                />
              </div>

              {/* Tab Navigation */}
              <div
                role="tablist"
                aria-label="Run inspection sections"
                className="flex flex-wrap gap-1 border-b border-solid border-white/16 pb-px"
              >
                {tabs.map((tab) => {
                  const active = activeTab === tab.key;
                  return (
                    <button
                      key={tab.key}
                      role="tab"
                      aria-selected={active}
                      type="button"
                      onClick={() => setActiveTab(tab.key)}
                      className={`h-[40px] cursor-pointer border-b-2 px-4 font-geist text-[13px] font-medium transition-colors whitespace-nowrap ${
                        active
                          ? "border-cyan-400 bg-cyan-500/[0.08] text-white"
                          : "border-transparent text-white/60 hover:text-white"
                      }`}
                    >
                      {tab.label}
                    </button>
                  );
                })}
              </div>

              {activeTab === "overview" && (
                <KeyValueTable
                  title="Run Overview"
                  entries={[
                    { key: "run_id", value: decodedRunId, mono: true },
                    {
                      key: "experiment_id",
                      value: (
                        <Link
                          to={`/console/experiments/${encodeURIComponent(decodedExpId)}`}
                          className="text-cyan-300 hover:underline"
                        >
                          {decodedExpId}
                        </Link>
                      ),
                      mono: true,
                    },
                    {
                      key: "status",
                      value: <StatusIndicator value={readField(run, "status", "state")} showRaw />,
                    },
                    { key: "started_at", value: formatTimestamp(startRaw), mono: true },
                    { key: "finished_at", value: formatTimestamp(endRaw), mono: true },
                    { key: "duration", value: durationLabel, mono: true },
                    { key: "framework", value: readField(run, "framework", "runtime") },
                    {
                      key: "architecture",
                      value: readField(run, "architecture", "model_architecture"),
                    },
                  ]}
                />
              )}

              {activeTab === "parameters" && (
                <KeyValueTable
                  title="Training & Model Configuration Parameters"
                  entries={parametersList}
                />
              )}

              {activeTab === "metrics" && (
                <div className="space-y-5">
                  {metricSeries.length > 0 ? (
                    <MetricChart
                      title="Metric Progression"
                      subtitle="Backend time-series telemetry"
                      type="line"
                      xKey="step"
                      data={metricSeries}
                      seriesKeys={seriesKeys}
                    />
                  ) : (
                    <MetricChart
                      title="Reported Scalar Metrics"
                      subtitle="Snapshot metrics reported by backend"
                      type="bar"
                      xKey="metric"
                      data={Object.entries(scalarMetrics).map(([metric, value]) => ({
                        metric,
                        value,
                      }))}
                      seriesKeys={Object.keys(scalarMetrics).length > 0 ? ["value"] : []}
                    />
                  )}

                  <KeyValueTable
                    title="Recorded Evaluation Metrics"
                    entries={Object.entries(scalarMetrics).map(([k, v]) => ({
                      key: k,
                      value: v.toFixed(6).replace(/\.?0+$/, ""),
                      mono: true,
                    }))}
                    emptyMessage="No numerical metrics were returned for this run."
                  />
                </div>
              )}

              {activeTab === "artifacts" && (
                <ArtifactList
                  artifacts={artifacts}
                  downloadingId={downloadingId}
                  onDownload={async (art) => {
                    try {
                      setDownloadingId(art.id);
                      await downloadBackendArtifact(
                        downloadOp,
                        art.id,
                        art.name,
                        { run_id: decodedRunId },
                        typeof art.raw.download_url === "string" ? art.raw.download_url : undefined,
                        { refreshPath: capabilities.auth.refresh?.path },
                      );
                      pushNotice({
                        kind: "success",
                        title: "Artifact downloaded",
                        detail: art.name,
                      });
                    } catch (err) {
                      pushNotice({
                        kind: "error",
                        title: "Artifact download failed",
                        detail: (err as Error).message,
                      });
                    } finally {
                      setDownloadingId(null);
                    }
                  }}
                />
              )}

              {activeTab === "compare" && (
                <div className="space-y-5">
                  <div className="console-panel border border-solid border-white/16 p-4">
                    <p className="font-geist text-[13px] font-medium text-white">
                      Select Runs to Compare
                    </p>
                    <p className="mt-0.5 font-geist text-[12px] text-white/55">
                      Choose two or more runs from experiment {decodedExpId}. Unreported metrics remain blank (`—`).
                    </p>
                    <div className="mt-3 flex flex-wrap gap-2">
                      {peerRuns.map((pr, idx) => {
                        const prId = readField(pr, "run_id", "id");
                        const active = selectedCompareIds.includes(prId);
                        return (
                          <button
                            key={`${prId}-${idx}`}
                            type="button"
                            onClick={() =>
                              setSelectedCompareIds((prev) =>
                                prev.includes(prId)
                                  ? prev.filter((x) => x !== prId)
                                  : [...prev, prId],
                              )
                            }
                            aria-pressed={active}
                            className={`inline-flex h-8 cursor-pointer items-center border border-solid px-3 font-geist-mono text-[12px] ${
                              active
                                ? "border-cyan-400/60 bg-cyan-500/15 text-cyan-200"
                                : "border-white/20 text-white/70 hover:border-white/50"
                            }`}
                          >
                            {prId}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  {comparedRuns.length < 2 ? (
                    <EmptyState
                      title="Select at least 2 runs"
                      description="Select another run above to render metric comparisons and configuration differences."
                    />
                  ) : (
                    <>
                      <MetricChart
                        title="Multi-Run Metric Comparison"
                        type="bar"
                        xKey="metric"
                        data={comparisonChartData}
                        seriesKeys={comparison.runIds}
                      />
                      <RunComparisonTable
                        runIds={comparison.runIds}
                        metricRows={comparison.metricRows}
                        parameterRows={comparison.parameterRows}
                      />
                    </>
                  )}
                </div>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
};
