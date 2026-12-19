/* eslint-disable */
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ShieldCheck } from "lucide-react";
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
  ConfirmationDialog,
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

const readCandidateId = (row: GenericRecord): string =>
  readField(row, "id", "candidate_id");

export const CandidatesPage = () => {
  const navigate = useNavigate();
  const { config, capabilities, permissions } = useConsoleEnvironment();
  const listOp = capabilities.bindings.candidates.list;
  const evalOp =
    capabilities.bindings.candidates.actions.evaluate ??
    capabilities.bindings.candidates.actions.gate ??
    capabilities.bindings.candidates.actions.verify;

  const [searchQuery, setSearchQuery] = useState("");
  const [verificationFilter, setVerificationFilter] = useState("all");
  const [gateFilter, setGateFilter] = useState("all");
  const [sortBy, setSortBy] = useState<"created" | "id">("created");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const [page, setPage] = useState(1);

  const [pendingEvalId, setPendingEvalId] = useState<string | null>(null);
  const [evalNotice, setEvalNotice] = useState<string | null>(null);

  const serverQueryParams = useMemo(() => {
    const params: Record<string, string | number> = {};
    const searchParam = supportsQueryParam(listOp, "search", "q", "query");
    const verParam = supportsQueryParam(listOp, "verification_status", "status");
    const gateParam = supportsQueryParam(listOp, "gate_status", "quality_gate_status");
    const limitParam = supportsQueryParam(listOp, "limit", "page_size");
    if (searchParam && searchQuery.trim()) params[searchParam] = searchQuery.trim();
    if (verParam && verificationFilter !== "all") params[verParam] = verificationFilter;
    if (gateParam && gateFilter !== "all") params[gateParam] = gateFilter;
    if (limitParam) params[limitParam] = 100;
    return Object.keys(params).length > 0 ? params : undefined;
  }, [listOp, searchQuery, verificationFilter, gateFilter]);

  const listQuery = useBackendCollection("candidates", listOp, serverQueryParams);
  const actionMutation = useBackendAction(["candidates"]);
  const rawItems = listQuery.data?.items ?? [];

  const verificationOptions = useMemo(() => {
    const s = new Set<string>();
    rawItems.forEach((r) => {
      const v = readField(r, "verification_status", "integrity_status", "status");
      if (v !== "—") s.add(v);
    });
    return Array.from(s).sort();
  }, [rawItems]);

  const gateOptions = useMemo(() => {
    const s = new Set<string>();
    rawItems.forEach((r) => {
      const g = readField(r, "gate_status", "quality_gate_status", "gate_decision");
      if (g !== "—") s.add(g);
    });
    return Array.from(s).sort();
  }, [rawItems]);

  const processedRows = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const filtered = rawItems.filter((row) => {
      if (verificationFilter !== "all") {
        const v = readField(row, "verification_status", "integrity_status", "status");
        if (v.toLowerCase() !== verificationFilter.toLowerCase()) return false;
      }
      if (gateFilter !== "all") {
        const g = readField(row, "gate_status", "quality_gate_status", "gate_decision");
        if (g.toLowerCase() !== gateFilter.toLowerCase()) return false;
      }
      if (!q) return true;
      return JSON.stringify(row).toLowerCase().includes(q);
    });
    return sortRecords(filtered, sortBy, sortDir, (row, key) => {
      if (key === "id") return readCandidateId(row);
      return String(row.created_at ?? row.createdAt ?? row.updated_at ?? "");
    });
  }, [rawItems, searchQuery, verificationFilter, gateFilter, sortBy, sortDir]);

  const { pageRows, totalPages, currentPage } = paginateRecords(processedRows, page, PAGE_SIZE);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Candidates"
        description="Model versions submitted for independent artifact integrity verification and quality-gate evaluation prior to release engineering."
        lastUpdated={listQuery.data?.fetchedAt}
      />

      {!capabilities.sections.candidates.supported ? (
        <EndpointGapState
          featureName="Candidates"
          reason={capabilities.sections.candidates.reason}
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <>
          <SuccessToastInline message={evalNotice} />
          <ErrorPanel error={listQuery.error ?? actionMutation.error} onRetry={() => listQuery.refetch()} />

          <FilterBar
            meta={
              <span>
                {processedRows.length} candidate{processedRows.length === 1 ? "" : "s"}
              </span>
            }
          >
            <SearchInput
              value={searchQuery}
              onChange={(next) => {
                setSearchQuery(next);
                setPage(1);
              }}
              placeholder="Search candidate ID, model, run, or status..."
            />

            <select
              aria-label="Filter by verification status"
              value={verificationFilter}
              onChange={(e) => {
                setVerificationFilter(e.target.value);
                setPage(1);
              }}
              className="h-[40px] cursor-pointer border border-solid border-white/16 bg-[#171717] px-3 font-geist text-[13px] text-white/85 focus-visible:outline-2 focus-visible:outline-cyan-400"
            >
              <option value="all">All verification</option>
              {verificationOptions.map((v) => (
                <option key={v} value={v}>
                  {v}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by quality-gate status"
              value={gateFilter}
              onChange={(e) => {
                setGateFilter(e.target.value);
                setPage(1);
              }}
              className="h-[40px] cursor-pointer border border-solid border-white/16 bg-[#171717] px-3 font-geist text-[13px] text-white/85 focus-visible:outline-2 focus-visible:outline-cyan-400"
            >
              <option value="all">All quality gates</option>
              {gateOptions.map((g) => (
                <option key={g} value={g}>
                  {g}
                </option>
              ))}
            </select>

            <select
              aria-label="Sort candidates"
              value={`${sortBy}:${sortDir}`}
              onChange={(e) => {
                const [by, dir] = e.target.value.split(":") as ["created" | "id", "asc" | "desc"];
                setSortBy(by);
                setSortDir(dir);
                setPage(1);
              }}
              className="h-[40px] cursor-pointer border border-solid border-white/16 bg-[#171717] px-3 font-geist text-[13px] text-white/85 focus-visible:outline-2 focus-visible:outline-cyan-400"
            >
              <option value="created:desc">Newest first</option>
              <option value="created:asc">Oldest first</option>
              <option value="id:asc">Candidate ID (A–Z)</option>
            </select>
          </FilterBar>

          {listQuery.isLoading ? (
            <LoadingSkeleton rows={6} />
          ) : processedRows.length === 0 ? (
            <EmptyState
              title="No candidates submitted"
              description={
                rawItems.length > 0
                  ? "No candidates match your active search or status filters."
                  : "Promote a completed experiment run to a candidate checkpoint to run integrity verification and quality gates."
              }
              cliHint="modelship candidate create --run run_84f2a"
            />
          ) : (
            <div className="space-y-3">
              <div className="console-panel overflow-x-auto border border-solid border-white/16">
                <table className="w-full min-w-[820px] border-collapse text-left">
                  <thead>
                    <tr className="border-b border-solid border-white/16 bg-[#161616]/75 font-geist text-[12px] font-medium text-white/55">
                      <th className="px-4 py-2.5">Candidate ID</th>
                      <th className="px-4 py-2.5">Model / Run</th>
                      <th className="px-4 py-2.5">Verification</th>
                      <th className="px-4 py-2.5">Quality Gate</th>
                      <th className="px-4 py-2.5">Created</th>
                      <th className="px-4 py-2.5 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/10">
                    {pageRows.map((row, idx) => {
                      const candId = readCandidateId(row);
                      const detailHref =
                        candId !== "—"
                          ? `/console/candidates/${encodeURIComponent(candId)}`
                          : undefined;
                      const modelRef = readField(row, "model_id", "model_name", "model");
                      const runRef = readField(row, "run_id", "source_run_id");
                      const expRef = readField(row, "experiment_id", "experiment");
                      const verRaw = readField(
                        row,
                        "verification_status",
                        "integrity_status",
                        "status",
                      );
                      const gateRaw = readField(
                        row,
                        "gate_status",
                        "quality_gate_status",
                        "gate_decision",
                      );

                      return (
                        <tr
                          key={`${candId}-${idx}`}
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
                          className={`h-[48px] transition-colors focus-visible:outline-2 focus-visible:outline-cyan-400 focus-visible:-outline-offset-2 ${
                            detailHref
                              ? "cursor-pointer hover:bg-cyan-500/[0.04]"
                              : "hover:bg-white/[0.02]"
                          }`}
                        >
                          <td className="px-4 py-2.5 font-geist-mono text-[12.5px]">
                            {detailHref ? (
                              <Link
                                to={detailHref}
                                onClick={(e) => e.stopPropagation()}
                                className="font-medium text-cyan-300 hover:underline"
                              >
                                {candId}
                              </Link>
                            ) : (
                              candId
                            )}
                          </td>
                          <td className="px-4 py-2.5">
                            <div className="flex flex-col text-[12px]">
                              {modelRef !== "—" ? (
                                <Link
                                  to={`/console/models/${encodeURIComponent(modelRef)}`}
                                  onClick={(e) => e.stopPropagation()}
                                  className="font-geist text-white hover:text-cyan-300"
                                >
                                  {modelRef}
                                </Link>
                              ) : (
                                <span className="text-white/45">—</span>
                              )}
                              {runRef !== "—" && expRef !== "—" ? (
                                <Link
                                  to={`/console/experiments/${encodeURIComponent(expRef)}/runs/${encodeURIComponent(runRef)}`}
                                  onClick={(e) => e.stopPropagation()}
                                  className="font-geist-mono text-[11px] text-white/50 hover:text-cyan-300"
                                >
                                  Run: {runRef}
                                </Link>
                              ) : runRef !== "—" ? (
                                <span className="font-geist-mono text-[11px] text-white/45">
                                  Run: {runRef}
                                </span>
                              ) : null}
                            </div>
                          </td>
                          <td className="px-4 py-2.5">
                            <StatusIndicator value={verRaw} showRaw />
                          </td>
                          <td className="px-4 py-2.5">
                            <StatusIndicator value={gateRaw} showRaw />
                          </td>
                          <td className="px-4 py-2.5 font-geist-mono text-[12px] tabular-nums text-white/60">
                            {formatTimestamp(row.created_at ?? row.createdAt)}
                          </td>
                          <td className="px-4 py-2.5 text-right">
                            <div className="inline-flex items-center gap-2">
                              {detailHref && (
                                <Link
                                  to={detailHref}
                                  onClick={(e) => e.stopPropagation()}
                                  className="inline-flex h-8 items-center border border-solid border-white/20 px-2.5 font-geist text-[12px] text-white/80 hover:border-white/50"
                                >
                                  Inspect
                                </Link>
                              )}
                              {evalOp && permissions.canOperateLifecycle && candId !== "—" && (
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setEvalNotice(null);
                                    setPendingEvalId(candId);
                                  }}
                                  className="inline-flex h-8 cursor-pointer items-center gap-1 border border-solid border-cyan-400/50 bg-cyan-500/12 px-2.5 font-geist text-[12px] text-cyan-100 hover:bg-cyan-500/20"
                                >
                                  <ShieldCheck className="size-3.5" aria-hidden="true" />
                                  <span>Evaluate</span>
                                </button>
                              )}
                            </div>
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

          <ConfirmationDialog
            open={Boolean(pendingEvalId)}
            title="Run Candidate Evaluation"
            description={`Submit evaluation request (${evalOp?.method} ${evalOp?.path}) for candidate ${pendingEvalId}? Open candidate details after submission to track live verification and quality-gate progress.`}
            confirmLabel="Start Evaluation"
            pending={actionMutation.isPending}
            onCancel={() => setPendingEvalId(null)}
            onConfirm={async () => {
              if (!evalOp || !pendingEvalId) return;
              const targetId = pendingEvalId;
              try {
                await actionMutation.mutateAsync({
                  op: evalOp,
                  pathParams: { candidate_id: targetId, id: targetId },
                  actionLabel: `Evaluate candidate ${targetId}`,
                });
                setPendingEvalId(null);
                setEvalNotice(`Evaluation request submitted for candidate ${targetId}.`);
                navigate(`/console/candidates/${encodeURIComponent(targetId)}`);
              } catch {
                setPendingEvalId(null);
              }
            }}
          />
        </>
      )}
    </div>
  );
};
