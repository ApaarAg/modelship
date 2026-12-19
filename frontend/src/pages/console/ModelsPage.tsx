/* eslint-disable */
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import {
  formatTimestamp,
  readField,
  useBackendCollection,
} from "@/hooks/useBackendCollection";
import { EndpointGapState, PageHeader } from "@/components/console/console-ui";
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
  paginateRecords,
  sortRecords,
  supportsQueryParam,
} from "@/services/ml-workflow-helpers";
import type { GenericRecord } from "@/types/console";

const PAGE_SIZE = 10;

const readModelId = (row: GenericRecord): string =>
  readField(row, "id", "model_id", "name");

const readLatestEntityRef = (row: GenericRecord): { label: string; to?: string } => {
  const rel = row.latest_release_id ?? (row.latest_release as GenericRecord | undefined)?.id;
  if (rel) {
    return { label: `Release ${rel}`, to: "/console/releases" };
  }
  const cand = row.latest_candidate_id ?? (row.latest_candidate as GenericRecord | undefined)?.id;
  if (cand) {
    return { label: `Candidate ${cand}`, to: `/console/candidates/${encodeURIComponent(String(cand))}` };
  }
  return { label: "No candidate/release" };
};

export const ModelsPage = () => {
  const navigate = useNavigate();
  const { config, capabilities } = useConsoleEnvironment();
  const listOp = capabilities.bindings.models.list;

  const [searchQuery, setSearchQuery] = useState("");
  const [frameworkFilter, setFrameworkFilter] = useState("all");
  const [sortBy, setSortBy] = useState<"updated" | "name">("updated");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const [page, setPage] = useState(1);

  const serverQueryParams = useMemo(() => {
    const params: Record<string, string | number> = {};
    const searchParam = supportsQueryParam(listOp, "search", "q", "query", "name");
    const fwParam = supportsQueryParam(listOp, "framework", "architecture");
    const limitParam = supportsQueryParam(listOp, "limit", "page_size");
    if (searchParam && searchQuery.trim()) params[searchParam] = searchQuery.trim();
    if (fwParam && frameworkFilter !== "all") params[fwParam] = frameworkFilter;
    if (limitParam) params[limitParam] = 100;
    return Object.keys(params).length > 0 ? params : undefined;
  }, [listOp, searchQuery, frameworkFilter]);

  const listQuery = useBackendCollection("models", listOp, serverQueryParams);
  const rawItems = listQuery.data?.items ?? [];

  const availableFrameworks = useMemo(() => {
    const set = new Set<string>();
    for (const r of rawItems) {
      const fw = readField(r, "framework", "runtime");
      if (fw !== "—") set.add(fw);
    }
    return Array.from(set).sort();
  }, [rawItems]);

  const processedRows = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const filtered = rawItems.filter((row) => {
      if (frameworkFilter !== "all") {
        const fw = readField(row, "framework", "runtime");
        if (fw.toLowerCase() !== frameworkFilter.toLowerCase()) return false;
      }
      if (!q) return true;
      return JSON.stringify(row).toLowerCase().includes(q);
    });
    return sortRecords(filtered, sortBy, sortDir, (row, key) => {
      if (key === "name") return readField(row, "name", "model_name", "id");
      return String(row.updated_at ?? row.updatedAt ?? row.created_at ?? row.createdAt ?? "");
    });
  }, [rawItems, searchQuery, frameworkFilter, sortBy, sortDir]);

  const { pageRows, totalPages, currentPage } = paginateRecords(processedRows, page, PAGE_SIZE);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Models"
        description="Registered model catalog separating base model records from verified candidates and immutable releases. Model records require candidate verification and release authorization before deployment."
        lastUpdated={listQuery.data?.fetchedAt}
      />

      {!capabilities.sections.models.supported ? (
        <EndpointGapState
          featureName="Models"
          reason={capabilities.sections.models.reason}
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <>
          <ErrorPanel error={listQuery.error} onRetry={() => listQuery.refetch()} />

          <FilterBar
            meta={
              <span>
                {processedRows.length} model{processedRows.length === 1 ? "" : "s"}
              </span>
            }
          >
            <SearchInput
              value={searchQuery}
              onChange={(next) => {
                setSearchQuery(next);
                setPage(1);
              }}
              placeholder="Search model name, ID, or architecture..."
            />

            <select
              aria-label="Filter models by framework"
              value={frameworkFilter}
              onChange={(e) => {
                setFrameworkFilter(e.target.value);
                setPage(1);
              }}
              className="h-[40px] cursor-pointer border border-solid border-white/16 bg-[#171717] px-3 font-geist text-[13px] text-white/85 focus-visible:outline-2 focus-visible:outline-cyan-400"
            >
              <option value="all">All frameworks</option>
              {availableFrameworks.map((fw) => (
                <option key={fw} value={fw}>
                  {fw}
                </option>
              ))}
            </select>

            <select
              aria-label="Sort models"
              value={`${sortBy}:${sortDir}`}
              onChange={(e) => {
                const [by, dir] = e.target.value.split(":") as ["updated" | "name", "asc" | "desc"];
                setSortBy(by);
                setSortDir(dir);
                setPage(1);
              }}
              className="h-[40px] cursor-pointer border border-solid border-white/16 bg-[#171717] px-3 font-geist text-[13px] text-white/85 focus-visible:outline-2 focus-visible:outline-cyan-400"
            >
              <option value="updated:desc">Newest first</option>
              <option value="updated:asc">Oldest first</option>
              <option value="name:asc">Name (A–Z)</option>
            </select>
          </FilterBar>

          {listQuery.isLoading ? (
            <LoadingSkeleton rows={6} />
          ) : processedRows.length === 0 ? (
            <EmptyState
              title="No models registered"
              description={
                rawItems.length > 0
                  ? "No models match the active search or framework filter."
                  : "Register a verified model artifact from an experiment run via the ModelShip CLI or Python SDK."
              }
              cliHint="modelship model register fraud-classifier --run run_84f2a"
            />
          ) : (
            <div className="space-y-3">
              <div className="console-panel overflow-x-auto border border-solid border-white/16">
                <table className="w-full min-w-[780px] border-collapse text-left">
                  <thead>
                    <tr className="border-b border-solid border-white/16 bg-[#161616]/75 font-geist text-[12px] font-medium text-white/55">
                      <th className="px-4 py-2.5">Model</th>
                      <th className="px-4 py-2.5">Framework / Arch</th>
                      <th className="px-4 py-2.5">Version</th>
                      <th className="px-4 py-2.5">Experiment Ref</th>
                      <th className="px-4 py-2.5">Latest Candidate / Release</th>
                      <th className="px-4 py-2.5">Deploy Eligibility</th>
                      <th className="px-4 py-2.5">Updated / Created</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/10">
                    {pageRows.map((row, idx) => {
                      const modelId = readModelId(row);
                      const detailHref =
                        modelId !== "—"
                          ? `/console/models/${encodeURIComponent(modelId)}`
                          : undefined;
                      const latestRef = readLatestEntityRef(row);
                      const expRef = readField(row, "experiment_id", "experiment_name", "experiment");
                      const deployConfirmed = row.deployable === true || row.deployment_eligible === true;

                      return (
                        <tr
                          key={`${modelId}-${idx}`}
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
                                {readField(row, "name", "model_name", "id")}
                              </Link>
                            ) : (
                              <span className="font-geist text-[13px] font-medium text-white">
                                {readField(row, "name", "model_name", "id")}
                              </span>
                            )}
                            <span className="block font-geist-mono text-[11px] text-white/45">
                              {modelId}
                            </span>
                          </td>
                          <td className="px-4 py-2.5 font-geist text-[12.5px] text-white/80">
                            <span>{readField(row, "framework", "runtime")}</span>
                            <span className="block font-geist-mono text-[11px] text-white/45">
                              {readField(row, "architecture", "model_architecture")}
                            </span>
                          </td>
                          <td className="px-4 py-2.5 font-geist-mono text-[12px] text-white/75">
                            {readField(row, "version", "latest_version")}
                          </td>
                          <td className="px-4 py-2.5 font-geist-mono text-[12px]">
                            {expRef !== "—" ? (
                              <Link
                                to={`/console/experiments/${encodeURIComponent(expRef)}`}
                                onClick={(e) => e.stopPropagation()}
                                className="text-cyan-300 hover:underline"
                              >
                                {expRef}
                              </Link>
                            ) : (
                              <span className="text-white/45">—</span>
                            )}
                          </td>
                          <td className="px-4 py-2.5 font-geist-mono text-[12px]">
                            {latestRef.to ? (
                              <Link
                                to={latestRef.to}
                                onClick={(e) => e.stopPropagation()}
                                className="text-cyan-300 hover:underline"
                              >
                                {latestRef.label}
                              </Link>
                            ) : (
                              <span className="text-white/50">{latestRef.label}</span>
                            )}
                          </td>
                          <td className="px-4 py-2.5">
                            {deployConfirmed ? (
                              <StatusIndicator value="eligible" />
                            ) : (
                              <span className="font-geist-mono text-[11px] text-white/45">
                                Registry record only
                              </span>
                            )}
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
    </div>
  );
};
