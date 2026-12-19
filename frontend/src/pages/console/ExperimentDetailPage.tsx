/* eslint-disable */
import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft, GitCompare, X } from "lucide-react";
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
  extractNumericMetrics,
  flattenParameters,
  normalizeArtifacts,
  supportsQueryParam,
} from "@/services/ml-workflow-helpers";
import type { GenericRecord } from "@/types/console";

export const ExperimentDetailPage = () => {
  const { experimentId } = useParams<{ experimentId: string }>();
  const decodedId = experimentId ?? "";
  const { config, capabilities, pushNotice } = useConsoleEnvironment();

  const detailOp = capabilities.bindings.experiments.detail;
  const nestedRunsOp = capabilities.bindings.experiments.actions.runs;
  const runsListOp = capabilities.bindings.runs.list;
  const downloadOp = capabilities.bindings.artifacts.actions.download;

  const detailQuery = useBackendDetail(
    "experiment-detail",
    detailOp,
    decodedId ? { experiment_id: decodedId, id: decodedId } : undefined,
  );

  // Fetch associated runs via dedicated /experiments/{id}/runs OR /runs?experiment_id=...
  const nestedRunsQuery = useBackendDetail(
    "experiment-runs-nested",
    nestedRunsOp,
    decodedId ? { experiment_id: decodedId, id: decodedId } : undefined,
  );

  const expFilterParam = supportsQueryParam(runsListOp, "experiment_id", "experiment");
  const flatRunsQuery = useBackendCollection(
    `experiment-runs-flat-${decodedId}`,
    !nestedRunsOp ? runsListOp : undefined,
    expFilterParam && decodedId ? { [expFilterParam]: decodedId } : undefined,
  );

  const [selectedCompareIds, setSelectedCompareIds] = useState<string[]>([]);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const experiment = detailQuery.data?.data ?? null;

  const runs: GenericRecord[] = useMemo(() => {
    const nestedRaw = nestedRunsQuery.data?.data;
    if (nestedRaw) {
      if (Array.isArray(nestedRaw)) return nestedRaw as GenericRecord[];
      const candidate =
        (nestedRaw as GenericRecord).items ??
        (nestedRaw as GenericRecord).runs ??
        (nestedRaw as GenericRecord).data;
      if (Array.isArray(candidate)) return candidate as GenericRecord[];
    }
    if (experiment && Array.isArray(experiment.runs)) {
      return experiment.runs as GenericRecord[];
    }
    const flatItems = flatRunsQuery.data?.items ?? [];
    if (flatItems.length > 0) {
      return flatItems.filter((r) => {
        const refExp = r.experiment_id ?? r.experiment;
        return refExp === undefined || String(refExp) === decodedId;
      });
    }
    return [];
  }, [nestedRunsQuery.data?.data, experiment, flatRunsQuery.data?.items, decodedId]);

  const toggleCompareRun = (runId: string) => {
    setSelectedCompareIds((prev) =>
      prev.includes(runId) ? prev.filter((id) => id !== runId) : [...prev, runId],
    );
  };

  const comparedRuns = useMemo(
    () =>
      runs.filter((r) =>
        selectedCompareIds.includes(readField(r, "run_id", "id")),
      ),
    [runs, selectedCompareIds],
  );

  const comparison = useMemo(() => computeRunComparison(comparedRuns), [comparedRuns]);

  const comparisonChartData = useMemo(() => {
    if (comparison.metricRows.length === 0) return [];
    return comparison.metricRows.slice(0, 8).map((row) => {
      const point: Record<string, number | string | undefined> = { metric: row.metric };
      for (const id of comparison.runIds) {
        point[id] = row.values[id];
      }
      return point;
    });
  }, [comparison]);

  const expParams = useMemo(() => {
    if (!experiment) return [];
    const flat = flattenParameters(experiment.parameters ?? experiment.params ?? experiment.config);
    return Object.entries(flat).map(([key, value]) => ({ key, value, mono: true }));
  }, [experiment]);

  const expMetrics = useMemo(() => {
    if (!experiment) return [];
    const num = extractNumericMetrics(
      experiment.metrics ?? experiment.best_metrics ?? experiment.summary_metrics,
    );
    return Object.entries(num).map(([key, val]) => ({
      key,
      value: val.toFixed(4).replace(/\.?0+$/, ""),
      mono: true,
    }));
  }, [experiment]);

  const artifacts = useMemo(() => {
    const raw =
      experiment?.artifacts ??
      runs.flatMap((r) => (Array.isArray(r.artifacts) ? r.artifacts : []));
    return normalizeArtifacts(raw, Boolean(downloadOp));
  }, [experiment, runs, downloadOp]);

  const runsLoading = nestedRunsQuery.isLoading || flatRunsQuery.isLoading;
  const activeError = detailQuery.error ?? nestedRunsQuery.error ?? flatRunsQuery.error;

  return (
    <div className="space-y-6">
      <PageHeader
        title={
          experiment
            ? readField(experiment, "name", "experiment_name", "id")
            : `Experiment · ${decodedId}`
        }
        description="Experiment configuration, associated training runs, parameters, metrics, artifacts, and multi-run comparison."
        lastUpdated={detailQuery.data?.fetchedAt}
        actions={
          <Link
            to="/console/experiments"
            className="inline-flex h-[40px] items-center gap-2 border border-solid border-white/25 px-4 font-geist text-[13px] font-medium text-white hover:border-cyan-400/60 whitespace-nowrap"
          >
            <ArrowLeft className="size-4" aria-hidden="true" />
            <span>All Experiments</span>
          </Link>
        }
      />

      {!capabilities.sections.experiments.supported ? (
        <EndpointGapState
          featureName="Experiment Details"
          reason={capabilities.sections.experiments.reason}
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <>
          <ErrorPanel
            error={activeError}
            onRetry={() => {
              detailQuery.refetch();
              nestedRunsQuery.refetch();
              flatRunsQuery.refetch();
            }}
          />

          {detailQuery.isLoading ? (
            <LoadingSkeleton rows={5} />
          ) : (
            <>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 desktop-sm:grid-cols-4">
                <MetricCard label="Experiment ID" value={decodedId || "—"} accent />
                <MetricCard
                  label="Status"
                  value={experiment ? readField(experiment, "status", "state") : "—"}
                />
                <MetricCard label="Tracked Runs" value={runsLoading ? "…" : runs.length} />
                <MetricCard
                  label="Created"
                  value={
                    experiment
                      ? formatTimestamp(experiment.created_at ?? experiment.createdAt).slice(0, 10)
                      : "—"
                  }
                />
              </div>

              {experiment && (
                <KeyValueTable
                  title="Experiment Metadata"
                  entries={[
                    { key: "experiment_id", value: decodedId, mono: true },
                    {
                      key: "name",
                      value: readField(experiment, "name", "experiment_name"),
                    },
                    {
                      key: "status",
                      value: <StatusIndicator value={readField(experiment, "status", "state")} showRaw />,
                    },
                    {
                      key: "description",
                      value: readField(experiment, "description"),
                    },
                    {
                      key: "created_at",
                      value: formatTimestamp(experiment.created_at ?? experiment.createdAt),
                      mono: true,
                    },
                    {
                      key: "updated_at",
                      value: formatTimestamp(experiment.updated_at ?? experiment.updatedAt),
                      mono: true,
                    },
                  ]}
                />
              )}

              {/* Associated Runs */}
              <section className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="font-gemunu text-[22px] font-medium text-white">
                      Associated Runs
                    </h2>
                    <p className="font-geist text-[12.5px] text-white/55">
                      Select two or more runs to compare comparable metrics and configuration differences.
                    </p>
                  </div>
                  {selectedCompareIds.length > 0 && (
                    <button
                      type="button"
                      onClick={() => setSelectedCompareIds([])}
                      className="inline-flex h-8 cursor-pointer items-center gap-1.5 border border-solid border-white/20 px-3 font-geist text-[12px] text-white/75 hover:border-white/50"
                    >
                      <X className="size-3.5" aria-hidden="true" />
                      <span>Clear Selection ({selectedCompareIds.length})</span>
                    </button>
                  )}
                </div>

                {runsLoading ? (
                  <LoadingSkeleton rows={4} />
                ) : runs.length === 0 ? (
                  <EmptyState
                    title="No runs recorded for this experiment"
                    description="Log training runs referencing this experiment ID via the Python SDK or CLI."
                    cliHint={`modelship run log --experiment ${decodedId}`}
                  />
                ) : (
                  <div className="console-panel overflow-x-auto border border-solid border-white/16">
                    <table className="w-full min-w-[760px] border-collapse text-left">
                      <thead>
                        <tr className="border-b border-solid border-white/16 bg-[#161616]/75 font-geist text-[12px] font-medium text-white/55">
                          <th className="px-4 py-2.5">Compare</th>
                          <th className="px-4 py-2.5">Run ID</th>
                          <th className="px-4 py-2.5">Status</th>
                          <th className="px-4 py-2.5">Parameters</th>
                          <th className="px-4 py-2.5">Metrics</th>
                          <th className="px-4 py-2.5">Created</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/10">
                        {runs.map((run, idx) => {
                          const rId = readField(run, "run_id", "id");
                          const checked = selectedCompareIds.includes(rId);
                          const numMetrics = extractNumericMetrics(
                            run.metrics ?? run.validation_metrics ?? run.training_metrics,
                          );
                          const metricPreview = Object.entries(numMetrics)
                            .slice(0, 3)
                            .map(([k, v]) => `${k}=${v.toFixed(4).replace(/\.?0+$/, "")}`)
                            .join(" · ");
                          const paramCount = Object.keys(
                            flattenParameters(run.parameters ?? run.params ?? run.config),
                          ).length;

                          return (
                            <tr key={`${rId}-${idx}`} className="h-[46px] hover:bg-white/[0.03]">
                              <td className="px-4 py-2.5">
                                <button
                                  type="button"
                                  disabled={rId === "—"}
                                  onClick={() => toggleCompareRun(rId)}
                                  aria-pressed={checked}
                                  className={`inline-flex h-8 cursor-pointer items-center gap-1.5 border border-solid px-2.5 font-geist-mono text-[11px] ${
                                    checked
                                      ? "border-cyan-400/60 bg-cyan-500/15 text-cyan-200"
                                      : "border-white/20 text-white/70 hover:border-white/50"
                                  }`}
                                >
                                  <GitCompare className="size-3" aria-hidden="true" />
                                  <span>{checked ? "Selected" : "Compare"}</span>
                                </button>
                              </td>
                              <td className="px-4 py-2.5 font-geist-mono text-[12.5px]">
                                {rId !== "—" ? (
                                  <Link
                                    to={`/console/experiments/${encodeURIComponent(decodedId)}/runs/${encodeURIComponent(rId)}`}
                                    className="font-medium text-cyan-300 hover:underline"
                                  >
                                    {rId}
                                  </Link>
                                ) : (
                                  "—"
                                )}
                              </td>
                              <td className="px-4 py-2.5">
                                <StatusIndicator value={readField(run, "status", "state")} />
                              </td>
                              <td className="px-4 py-2.5 font-geist-mono text-[12px] text-white/65">
                                {paramCount > 0 ? `${paramCount} params` : "—"}
                              </td>
                              <td className="px-4 py-2.5 font-geist-mono text-[12px] text-white/80">
                                {metricPreview || "—"}
                              </td>
                              <td className="px-4 py-2.5 font-geist-mono text-[12px] text-white/60">
                                {formatTimestamp(run.created_at ?? run.createdAt)}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>

              {/* Multi-Run Comparison */}
              {comparedRuns.length >= 2 && (
                <section className="space-y-4 border border-solid border-cyan-400/35 bg-[#161616]/85 p-5">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-solid border-white/14 pb-3">
                    <div>
                      <h2 className="font-gemunu text-[22px] font-medium text-white">
                        Run Comparison ({comparedRuns.length} runs)
                      </h2>
                      <p className="font-geist text-[12.5px] text-white/55">
                        Comparable numeric metrics and parameter differences across selected runs. Missing values stay blank (`—`).
                      </p>
                    </div>
                  </div>

                  <MetricChart
                    title="Comparable Run Metrics"
                    subtitle="Normalized side-by-side comparison"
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
                </section>
              )}

              {(expParams.length > 0 || expMetrics.length > 0) && (
                <div className="grid grid-cols-1 gap-6 desktop-sm:grid-cols-2">
                  <KeyValueTable title="Experiment Parameters" entries={expParams} />
                  <KeyValueTable
                    title="Summary Metrics"
                    entries={expMetrics}
                    emptyMessage="No summary metrics recorded at the experiment level."
                  />
                </div>
              )}

              <section className="space-y-3">
                <h2 className="font-gemunu text-[22px] font-medium text-white">
                  Artifact References
                </h2>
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
                        undefined,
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
              </section>
            </>
          )}
        </>
      )}
    </div>
  );
};
