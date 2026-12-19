/* eslint-disable */
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Plus, X } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import {
  formatTimestamp,
  readField,
  useBackendAction,
  useBackendCollection,
} from "@/hooks/useBackendCollection";
import {
  EndpointGapState,
  PageHeader,
  SuccessToastInline,
} from "@/components/console/console-ui";
import {
  EmptyState,
  ErrorPanel,
  FilterBar,
  LoadingSkeleton,
  Pagination,
  SearchInput,
  StatusIndicator,
} from "@/components/console/workflow-ui";
import {
  extractNumericMetrics,
  paginateRecords,
  sortRecords,
  supportsQueryParam,
} from "@/services/ml-workflow-helpers";
import type { GenericRecord } from "@/types/console";

const PAGE_SIZE = 10;

const readExperimentId = (row: GenericRecord): string =>
  readField(row, "id", "experiment_id");

const readExperimentBestMetric = (row: GenericRecord): string => {
  const direct = row.best_metric ?? row.best_score ?? row.top_metric;
  if (typeof direct === "number" && Number.isFinite(direct)) return direct.toFixed(4).replace(/\.?0+$/, "");
  if (typeof direct === "string" && direct.trim()) return direct;
  if (direct && typeof direct === "object") {
    const entries = Object.entries(direct as Record<string, unknown>);
    if (entries.length > 0) return `${entries[0][0]}: ${entries[0][1]}`;
  }
  const metricsObj = extractNumericMetrics(
    row.metrics ?? row.validation_metrics ?? row.val_metrics ?? row.training_metrics,
  );
  const first = Object.entries(metricsObj)[0];
  return first ? `${first[0]}: ${first[1].toFixed(4).replace(/\.?0+$/, "")}` : "—";
};

const readRunCount = (row: GenericRecord): string => {
  const direct = row.run_count ?? row.runs_count ?? row.total_runs;
  if (typeof direct === "number" && Number.isFinite(direct)) return String(direct);
  if (Array.isArray(row.runs)) return String(row.runs.length);
  return "—";
};

const readLatestRunId = (row: GenericRecord): string | undefined => {
  const direct = row.latest_run_id ?? row.last_run_id;
  if (typeof direct === "string" && direct.trim()) return direct;
  if (row.latest_run && typeof row.latest_run === "object") {
    const lr = row.latest_run as GenericRecord;
    const id = lr.id ?? lr.run_id;
    if (id !== undefined) return String(id);
  }
  if (Array.isArray(row.runs) && row.runs[0] && typeof row.runs[0] === "object") {
    const id = (row.runs[0] as GenericRecord).id ?? (row.runs[0] as GenericRecord).run_id;
    if (id !== undefined) return String(id);
  }
  return undefined;
};

export const ExperimentsPage = () => {
  const navigate = useNavigate();
  const { config, capabilities, permissions } = useConsoleEnvironment();
  const listOp = capabilities.bindings.experiments.list ?? capabilities.bindings.runs.list;
  const createOp = capabilities.bindings.experiments.actions.create;

  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [sortBy, setSortBy] = useState<"updated" | "name" | "runs">("updated");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const [page, setPage] = useState(1);

  const [createOpen, setCreateOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [createSuccess, setCreateSuccess] = useState<string | null>(null);

  const serverQueryParams = useMemo(() => {
    const params: Record<string, string | number> = {};
    const searchParam = supportsQueryParam(listOp, "search", "q", "query", "name");
    const statusParam = supportsQueryParam(listOp, "status", "state");
    const limitParam = supportsQueryParam(listOp, "limit", "page_size", "per_page");
    const offsetParam = supportsQueryParam(listOp, "offset");
    const pageParam = supportsQueryParam(listOp, "page");

    if (searchParam && searchQuery.trim()) params[searchParam] = searchQuery.trim();
    if (statusParam && statusFilter !== "all") params[statusParam] = statusFilter;
    if (limitParam) params[limitParam] = 100;
    if (offsetParam) params[offsetParam] = 0;
    else if (pageParam) params[pageParam] = 1;

    return Object.keys(params).length > 0 ? params : undefined;
  }, [listOp, searchQuery, statusFilter]);

  const listQuery = useBackendCollection("experiments", listOp, serverQueryParams);
  const createMutation = useBackendAction(["experiments"]);

  const rawItems = listQuery.data?.items ?? [];

  const availableStatuses = useMemo(() => {
    const set = new Set<string>();
    for (const r of rawItems) {
      const s = readField(r, "status", "state");
      if (s !== "—") set.add(s);
    }
    return Array.from(set).sort();
  }, [rawItems]);

  const processedRows = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const filtered = rawItems.filter((row) => {
      if (statusFilter !== "all") {
        const s = readField(row, "status", "state");
        if (s.toLowerCase() !== statusFilter.toLowerCase()) return false;
      }
      if (!q) return true;
      return JSON.stringify(row).toLowerCase().includes(q);
    });

    return sortRecords(filtered, sortBy, sortDir, (row, key) => {
      if (key === "name") return readField(row, "name", "experiment_name", "id");
      if (key === "runs") {
        const countStr = readRunCount(row);
        return countStr === "—" ? undefined : Number(countStr);
      }
      return String(row.updated_at ?? row.updatedAt ?? row.created_at ?? row.createdAt ?? "");
    });
  }, [rawItems, searchQuery, statusFilter, sortBy, sortDir]);

  const { pageRows, totalPages, currentPage } = paginateRecords(processedRows, page, PAGE_SIZE);

  useEffect(() => {
    if (!createOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !createMutation.isPending) {
        setCreateOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [createOpen, createMutation.isPending]);

  const handleCreateSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!createOp || !newName.trim()) return;
    const trimmedName = newName.trim();
    try {
      await createMutation.mutateAsync({
        op: createOp,
        body: {
          name: trimmedName,
          ...(newDesc.trim() ? { description: newDesc.trim() } : {}),
        },
        actionLabel: `Create experiment ${trimmedName}`,
      });
      setCreateSuccess(`Experiment "${trimmedName}" created.`);
      setNewName("");
      setNewDesc("");
      setCreateOpen(false);
    } catch {
      // Error surfaced via createMutation.error inside the dialog
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Experiments"
        description="Inspect ML experiments, tracked runs, parameters, and evaluation metrics logged from the ModelShip Python SDK or CLI."
        lastUpdated={listQuery.data?.fetchedAt}
        actions={
          createOp && permissions.canOperateLifecycle ? (
            <button
              type="button"
              onClick={() => {
                setCreateSuccess(null);
                setCreateOpen(true);
              }}
              className="inline-flex h-[40px] cursor-pointer items-center gap-2 border border-solid border-cyan-400/55 bg-cyan-400 px-4 font-geist text-[13px] font-medium text-[#111418] hover:opacity-90 whitespace-nowrap"
            >
              <Plus className="size-4" aria-hidden="true" />
              <span>Create Experiment</span>
            </button>
          ) : undefined
        }
      />

      {!capabilities.sections.experiments.supported ? (
        <EndpointGapState
          featureName="Experiments"
          reason={capabilities.sections.experiments.reason}
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <>
          <SuccessToastInline message={createSuccess} />
          <ErrorPanel error={listQuery.error} onRetry={() => listQuery.refetch()} />

          <FilterBar
            meta={
              <span>
                {processedRows.length} experiment{processedRows.length === 1 ? "" : "s"}
                {typeof listQuery.data?.total === "number" && listQuery.data.total > rawItems.length
                  ? ` (API total: ${listQuery.data.total})`
                  : ""}
              </span>
            }
          >
            <SearchInput
              value={searchQuery}
              onChange={(next) => {
                setSearchQuery(next);
                setPage(1);
              }}
              placeholder="Search experiment name, ID, or owner..."
            />

            <select
              aria-label="Filter experiments by status"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setPage(1);
              }}
              className="h-[40px] cursor-pointer border border-solid border-white/16 bg-[#171717] px-3 font-geist text-[13px] text-white/85 focus-visible:outline-2 focus-visible:outline-cyan-400"
            >
              <option value="all">All statuses</option>
              {availableStatuses.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>

            <select
              aria-label="Sort experiments"
              value={`${sortBy}:${sortDir}`}
              onChange={(e) => {
                const [by, dir] = e.target.value.split(":") as ["updated" | "name" | "runs", "asc" | "desc"];
                setSortBy(by);
                setSortDir(dir);
                setPage(1);
              }}
              className="h-[40px] cursor-pointer border border-solid border-white/16 bg-[#171717] px-3 font-geist text-[13px] text-white/85 focus-visible:outline-2 focus-visible:outline-cyan-400"
            >
              <option value="updated:desc">Newest first</option>
              <option value="updated:asc">Oldest first</option>
              <option value="name:asc">Name (A–Z)</option>
              <option value="runs:desc">Most runs</option>
            </select>
          </FilterBar>

          {listQuery.isLoading ? (
            <LoadingSkeleton rows={6} />
          ) : processedRows.length === 0 ? (
            <EmptyState
              title="No experiments logged"
              description={
                rawItems.length > 0
                  ? "No experiments match the active search or status filter."
                  : "Train a model in PyTorch, TensorFlow, or scikit-learn and submit tracked runs via the Python SDK or CLI."
              }
              cliHint={`from modelship import log_run\nlog_run(name="fraud-ranker", metrics={"auc": 0.942}, artifact="./model.pt")`}
            />
          ) : (
            <div className="space-y-3">
              <div className="console-panel overflow-x-auto border border-solid border-white/16">
                <table className="w-full min-w-[740px] border-collapse text-left">
                  <thead>
                    <tr className="border-b border-solid border-white/16 bg-[#161616]/75 font-geist text-[12px] font-medium text-white/55">
                      <th className="px-4 py-2.5">Experiment</th>
                      <th className="px-4 py-2.5">Run Count</th>
                      <th className="px-4 py-2.5">Latest Run</th>
                      <th className="px-4 py-2.5">Best Metric</th>
                      <th className="px-4 py-2.5">Status</th>
                      <th className="px-4 py-2.5">Updated / Created</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/10">
                    {pageRows.map((row, idx) => {
                      const expId = readExperimentId(row);
                      const expName = readField(row, "name", "experiment_name", "id");
                      const latestRun = readLatestRunId(row);
                      const detailHref =
                        expId !== "—"
                          ? `/console/experiments/${encodeURIComponent(expId)}`
                          : undefined;

                      return (
                        <tr
                          key={`${expId}-${idx}`}
                          tabIndex={detailHref ? 0 : undefined}
                          onClick={detailHref ? () => navigate(detailHref) : undefined}
                          onKeyDown={
                            detailHref
                              ? (e) => {
                                  if (e.key === "Enter" || e.key === " ") {
                                    e.preventDefault();
                                    navigate(detailHref);
                                  }
                                }
                              : undefined
                          }
                          className={`h-[46px] transition-colors focus-visible:outline-2 focus-visible:outline-cyan-400 focus-visible:-outline-offset-2 ${
                            detailHref
                              ? "cursor-pointer hover:bg-cyan-500/[0.04]"
                              : "hover:bg-white/[0.02]"
                          }`}
                        >
                          <td className="px-4 py-2.5">
                            {detailHref ? (
                              <Link
                                to={detailHref}
                                onClick={(e) => e.stopPropagation()}
                                className="font-geist text-[13px] font-medium text-white hover:text-cyan-300"
                              >
                                {expName}
                              </Link>
                            ) : (
                              <span className="font-geist text-[13px] font-medium text-white">
                                {expName}
                              </span>
                            )}
                            <span className="block font-geist-mono text-[11px] text-white/45">
                              {expId}
                            </span>
                          </td>
                          <td className="px-4 py-2.5 font-geist-mono text-[12.5px] tabular-nums text-white/80">
                            {readRunCount(row)}
                          </td>
                          <td className="px-4 py-2.5 font-geist-mono text-[12px]">
                            {latestRun && expId !== "—" ? (
                              <Link
                                to={`/console/experiments/${encodeURIComponent(expId)}/runs/${encodeURIComponent(latestRun)}`}
                                onClick={(e) => e.stopPropagation()}
                                className="text-cyan-300 hover:underline"
                              >
                                {latestRun}
                              </Link>
                            ) : (
                              <span className="text-white/45">—</span>
                            )}
                          </td>
                          <td className="px-4 py-2.5 font-geist-mono text-[12px] tabular-nums text-white/80">
                            {readExperimentBestMetric(row)}
                          </td>
                          <td className="px-4 py-2.5">
                            <StatusIndicator value={readField(row, "status", "state")} />
                          </td>
                          <td className="px-4 py-2.5 font-geist-mono text-[12px] tabular-nums text-white/60">
                            {formatTimestamp(row.updated_at ?? row.updatedAt ?? row.created_at ?? row.createdAt)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              <Pagination
                currentPage={currentPage}
                totalPages={totalPages}
                totalItems={processedRows.length}
                pageSize={PAGE_SIZE}
                onPageChange={setPage}
              />
            </div>
          )}
        </>
      )}

      {createOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="create-experiment-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
          onClick={(e) => {
            if (e.target === e.currentTarget && !createMutation.isPending) setCreateOpen(false);
          }}
        >
          <div className="w-full max-w-[460px] border border-solid border-white/22 bg-[#1a1a1a] shadow-2xl">
            <div className="flex items-center justify-between border-b border-solid border-white/14 px-5 py-3.5">
              <h2 id="create-experiment-title" className="font-gemunu text-[22px] font-medium text-white">
                Create Experiment
              </h2>
              <button
                type="button"
                aria-label="Close create experiment dialog"
                onClick={() => setCreateOpen(false)}
                className="inline-flex h-9 w-9 cursor-pointer items-center justify-center border border-solid border-white/16 text-white/70 hover:text-white"
              >
                <X className="size-4" />
              </button>
            </div>

            <form onSubmit={handleCreateSubmit} className="space-y-4 p-5">
              <ErrorPanel error={createMutation.error} />
              <div className="space-y-1.5">
                <label htmlFor="exp-name" className="block font-geist text-[12.5px] font-medium text-white/80">
                  Experiment Name
                </label>
                <input
                  id="exp-name"
                  required
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder="fraud-ranker-v4"
                  className="h-[40px] w-full border border-solid border-white/18 bg-[#141414] px-3 font-geist text-[13px] text-white focus-visible:outline-2 focus-visible:outline-cyan-400"
                />
              </div>
              <div className="space-y-1.5">
                <label htmlFor="exp-desc" className="block font-geist text-[12.5px] font-medium text-white/80">
                  Description (optional)
                </label>
                <textarea
                  id="exp-desc"
                  rows={3}
                  value={newDesc}
                  onChange={(e) => setNewDesc(e.target.value)}
                  placeholder="Objective, dataset split, or baseline context"
                  className="w-full border border-solid border-white/18 bg-[#141414] px-3 py-2 font-geist text-[13px] text-white focus-visible:outline-2 focus-visible:outline-cyan-400"
                />
              </div>
              <div className="flex items-center justify-end gap-2.5 pt-2">
                <button
                  type="button"
                  onClick={() => setCreateOpen(false)}
                  className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-white/20 px-4 font-geist text-[13px] text-white/75 hover:border-white/50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={createMutation.isPending || !newName.trim()}
                  className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-cyan-400/60 bg-cyan-400 px-4 font-geist text-[13px] font-medium text-[#111418] hover:opacity-90 disabled:opacity-50"
                >
                  {createMutation.isPending ? "Creating..." : "Create"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
