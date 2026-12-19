/* eslint-disable */
import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, Loader2, RefreshCw, ShieldCheck } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import {
  downloadBackendArtifact,
  formatTimestamp,
  readField,
  useBackendAction,
  useBackendDetail,
} from "@/hooks/useBackendCollection";
import { ApiClientError, invokeOperation } from "@/services/api-client";
import {
  EndpointGapState,
  PageHeader,
  SuccessToastInline,
} from "@/components/console/console-ui";
import {
  ArtifactList,
  ConfirmationDialog,
  EmptyState,
  ErrorPanel,
  GateResultCard,
  KeyValueTable,
  LoadingSkeleton,
  MetricCard,
  StatusIndicator,
  VerificationChecklist,
} from "@/components/console/workflow-ui";
import {
  deriveGateDecision,
  extractGateResults,
  extractVerificationChecklist,
  isEvaluationTerminalStatus,
  normalizeArtifacts,
  normalizeEvaluationJobState,
  sanitizeOpaqueReference,
} from "@/services/ml-workflow-helpers";
import type { GenericRecord } from "@/types/console";

type CandidateTabKey = "overview" | "verification" | "gates";

const extractFailureReasons = (candidate: GenericRecord | null): string[] => {
  if (!candidate) return [];
  const raw =
    candidate.failure_reasons ??
    candidate.validation_errors ??
    candidate.failures ??
    candidate.errors;
  if (Array.isArray(raw)) {
    return raw
      .map((item) =>
        typeof item === "string"
          ? item
          : typeof item === "object" && item
            ? String((item as GenericRecord).reason ?? (item as GenericRecord).message ?? JSON.stringify(item))
            : String(item),
      )
      .filter(Boolean);
  }
  if (typeof raw === "string" && raw.trim()) return [raw.trim()];
  return [];
};

export const CandidateDetailPage = () => {
  const { candidateId } = useParams<{ candidateId: string }>();
  const decodedId = candidateId ?? "";
  const queryClient = useQueryClient();
  const { config, capabilities, permissions, pushNotice } = useConsoleEnvironment();

  const [activeTab, setActiveTab] = useState<CandidateTabKey>("overview");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [conflictNotice, setConflictNotice] = useState<string | null>(null);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const detailOp = capabilities.bindings.candidates.detail;
  const manifestOp = capabilities.bindings.candidates.actions.manifest;
  const gatesOp = capabilities.bindings.candidates.actions.gates;
  const reportOp = capabilities.bindings.candidates.actions.report;
  const evalOp =
    capabilities.bindings.candidates.actions.evaluate ??
    capabilities.bindings.candidates.actions.gate ??
    capabilities.bindings.candidates.actions.verify;
  const verifyOnlyOp =
    capabilities.bindings.candidates.actions.verify &&
    capabilities.bindings.candidates.actions.verify !== evalOp
      ? capabilities.bindings.candidates.actions.verify
      : undefined;
  const jobStatusOp = capabilities.bindings.candidates.actions.jobStatus;
  const downloadOp = capabilities.bindings.artifacts.actions.download;

  const pathParams = useMemo(() => ({ candidate_id: decodedId, id: decodedId }), [decodedId]);
  const detailQ = useBackendDetail("candidate-detail", detailOp, decodedId ? pathParams : undefined);
  const manifestQ = useBackendDetail("candidate-manifest", manifestOp, decodedId ? pathParams : undefined);
  const gatesSubQ = useBackendDetail("candidate-gates", gatesOp, decodedId ? pathParams : undefined);
  const reportSubQ = useBackendDetail("candidate-report", reportOp, decodedId ? pathParams : undefined);

  const actionMutation = useBackendAction(
    ["candidates"],
    ["candidate-detail", "candidate-manifest", "candidate-gates", "candidate-report"],
  );

  const candidate = detailQ.data?.data ?? null;

  // Detect an active job ID either just submitted OR already returned by the backend candidate record
  const knownJobId = useMemo(() => {
    if (activeJobId) return activeJobId;
    const rawJob =
      candidate?.active_job_id ??
      candidate?.evaluation_job_id ??
      candidate?.job_id ??
      (candidate?.evaluation_job as GenericRecord | undefined)?.id;
    return typeof rawJob === "string" && rawJob.trim() ? rawJob.trim() : null;
  }, [activeJobId, candidate]);

  const jobPollQuery = useQuery<GenericRecord | null, ApiClientError>({
    queryKey: ["console", "eval-job", config.baseUrl, jobStatusOp?.id, decodedId, knownJobId],
    enabled: Boolean(config.baseUrl && jobStatusOp && knownJobId),
    retry: false,
    refetchInterval: (query) => {
      if (query.state.error) return false;
      const data = query.state.data;
      if (!data) return activeJobId ? 2000 : false;
      const state = normalizeEvaluationJobState(data.status ?? data.state);
      return isEvaluationTerminalStatus(state) ? false : 2500;
    },
    queryFn: async ({ signal }) => {
      if (!jobStatusOp || !knownJobId) return null;
      const res = await invokeOperation<GenericRecord>(jobStatusOp, {
        pathParams: {
          candidate_id: decodedId,
          evaluation_id: knownJobId,
          job_id: knownJobId,
          id: knownJobId,
        },
        signal,
        refreshPath: capabilities.auth.refresh?.path,
      });
      return res.data ?? null;
    },
  });

  const jobState = useMemo(() => {
    if (jobPollQuery.data) {
      return normalizeEvaluationJobState(jobPollQuery.data.status ?? jobPollQuery.data.state);
    }
    return normalizeEvaluationJobState(
      candidate?.evaluation_status ?? candidate?.job_status ?? candidate?.gate_execution_status,
    );
  }, [jobPollQuery.data, candidate]);

  useEffect(() => {
    if (activeJobId && isEvaluationTerminalStatus(jobState)) {
      for (const dk of ["candidate-detail", "candidate-manifest", "candidate-gates", "candidate-report"]) {
        queryClient.invalidateQueries({ queryKey: ["console", "detail", config.baseUrl, dk] });
      }
      queryClient.invalidateQueries({ queryKey: ["console", "collection", config.baseUrl, "candidates"] });
      setStatusNotice(
        jobState === "completed"
          ? `Evaluation job ${activeJobId} completed.`
          : `Evaluation job ${activeJobId} finished with status: failed.`,
      );
      setActiveJobId(null);
    }
  }, [activeJobId, jobState, queryClient, config.baseUrl]);

  const mergedCandidate = useMemo<GenericRecord | null>(() => {
    if (!candidate) return null;
    const extraGates = gatesSubQ.data?.data;
    const extraReport = reportSubQ.data?.data;
    return {
      ...candidate,
      ...(extraGates && typeof extraGates === "object" && !Array.isArray(extraGates)
        ? (extraGates as GenericRecord)
        : Array.isArray(extraGates)
          ? { quality_gate_results: extraGates }
          : {}),
      ...(extraReport ? { evaluation_report: extraReport } : {}),
    };
  }, [candidate, gatesSubQ.data?.data, reportSubQ.data?.data]);

  const verificationChecks = useMemo(
    () => extractVerificationChecklist(mergedCandidate),
    [mergedCandidate],
  );
  const gateResults = useMemo(() => extractGateResults(mergedCandidate), [mergedCandidate]);
  const failureReasons = useMemo(() => extractFailureReasons(mergedCandidate), [mergedCandidate]);

  const artifacts = useMemo(() => {
    const rawList: unknown[] = [];
    if (Array.isArray(mergedCandidate?.artifacts)) rawList.push(...mergedCandidate.artifacts);
    const reportObj = mergedCandidate?.evaluation_report as GenericRecord | undefined;
    if (reportObj && (reportObj.artifact_id || reportObj.id || reportObj.name)) {
      rawList.push({
        id: reportObj.artifact_id ?? reportObj.id ?? "evaluation-report",
        name: reportObj.name ?? "evaluation-report.json",
        type: reportObj.type ?? "application/json",
        size_bytes: reportObj.size_bytes,
        sha256: reportObj.sha256,
        download_url: reportObj.download_url,
      });
    }
    return normalizeArtifacts(rawList, Boolean(downloadOp));
  }, [mergedCandidate, downloadOp]);

  const verificationRaw = candidate
    ? readField(candidate, "verification_status", "integrity_status", "status")
    : "—";
  const gateRaw = candidate
    ? readField(candidate, "gate_status", "quality_gate_status", "gate_decision")
    : "—";
  const strictGateDecision = deriveGateDecision(
    candidate?.gate_decision ?? candidate?.gate_status ?? candidate?.quality_gate_status,
  );

  const triggerEvaluation = async (opToRun: NonNullable<typeof evalOp>, label: string) => {
    setConflictNotice(null);
    setStatusNotice(null);
    try {
      const res = await actionMutation.mutateAsync({
        op: opToRun,
        pathParams: { candidate_id: decodedId, id: decodedId },
        actionLabel: label,
      });
      const payload = (res.data && typeof res.data === "object" ? res.data : {}) as GenericRecord;
      const newJobId =
        typeof payload.job_id === "string"
          ? payload.job_id
          : typeof payload.evaluation_id === "string"
            ? payload.evaluation_id
            : typeof payload.id === "string" && payload.id !== decodedId
              ? payload.id
              : null;
      if (newJobId && jobStatusOp) {
        setActiveJobId(newJobId);
        setStatusNotice(`Queued evaluation job ${newJobId}. Polling backend job status...`);
      } else {
        setStatusNotice(`${label} submitted. Refreshed candidate evaluation record.`);
        detailQ.refetch();
        gatesSubQ.refetch();
        reportSubQ.refetch();
      }
      setConfirmOpen(false);
    } catch (err) {
      setConfirmOpen(false);
      if (err instanceof ApiClientError && (err.status === 409 || /already|in progress|conflict/i.test(err.message))) {
        setConflictNotice(
          `Evaluation already in progress or conflicted (HTTP ${err.status}): ${err.message}`,
        );
      }
    }
  };

  const modelIdRef = candidate ? readField(candidate, "model_id", "model_name", "model") : "—";
  const runIdRef = candidate ? readField(candidate, "run_id", "source_run_id") : "—";
  const expIdRef = candidate ? readField(candidate, "experiment_id", "experiment") : "—";
  const sha256 = candidate
    ? readField(candidate, "sha256", "artifact_sha256", "checksum")
    : "—";
  const opaqueArtifactRef = sanitizeOpaqueReference(
    candidate?.artifact_id ?? candidate?.artifact_uri,
  );

  const tabs: Array<{ key: CandidateTabKey; label: string }> = [
    { key: "overview", label: "Candidate Overview" },
    { key: "verification", label: `Verification (${verificationChecks.length})` },
    { key: "gates", label: `Quality Gates (${gateResults.length})` },
  ];

  return (
    <div className="space-y-6">
      <PageHeader
        title={`Candidate · ${decodedId}`}
        description="Candidate checkpoint manifest, artifact integrity verification, independent quality-gate evaluation, and failure diagnostics."
        lastUpdated={detailQ.data?.fetchedAt}
        actions={
          <div className="flex flex-wrap items-center gap-2.5">
            {verifyOnlyOp && permissions.canOperateLifecycle && (
              <button
                type="button"
                disabled={actionMutation.isPending}
                onClick={() => triggerEvaluation(verifyOnlyOp, `Verify candidate ${decodedId}`)}
                className="inline-flex h-[40px] cursor-pointer items-center gap-2 border border-solid border-white/25 px-4 font-geist text-[13px] font-medium text-white hover:border-cyan-400/60 disabled:opacity-50"
              >
                <span>Verify Artifacts</span>
              </button>
            )}
            {evalOp && permissions.canOperateLifecycle && (
              <button
                type="button"
                disabled={actionMutation.isPending || jobState === "queued" || jobState === "running"}
                onClick={() => setConfirmOpen(true)}
                className="inline-flex h-[40px] cursor-pointer items-center gap-2 border border-solid border-cyan-400/60 bg-cyan-400 px-4 font-geist text-[13px] font-medium text-[#111418] hover:opacity-90 disabled:opacity-50 whitespace-nowrap"
              >
                <ShieldCheck className="size-4" aria-hidden="true" />
                <span>
                  {jobState === "queued" || jobState === "running"
                    ? `Evaluation ${jobState}...`
                    : "Run Quality Evaluation"}
                </span>
              </button>
            )}
            <Link
              to="/console/candidates"
              className="inline-flex h-[40px] items-center gap-2 border border-solid border-white/25 px-4 font-geist text-[13px] font-medium text-white hover:border-white/60 whitespace-nowrap"
            >
              <ArrowLeft className="size-4" aria-hidden="true" />
              <span>Candidates</span>
            </Link>
          </div>
        }
      />

      {!capabilities.sections.candidates.supported || !detailOp ? (
        <EndpointGapState
          featureName="Candidate Details"
          reason={
            !config.baseUrl
              ? capabilities.sections.candidates.reason
              : "Connected OpenAPI specification does not expose GET /candidates/{candidate_id}."
          }
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <>
          <SuccessToastInline message={statusNotice} />
          <ErrorPanel error={detailQ.error ?? actionMutation.error} onRetry={() => detailQ.refetch()} />

          {conflictNotice && (
            <div
              role="alert"
              className="flex items-start gap-3 border border-solid border-[#D97706]/50 bg-[#D97706]/12 p-4 text-[#FCD34D]"
            >
              <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              <div className="font-geist text-[13px]">{conflictNotice}</div>
            </div>
          )}

          {!permissions.canOperateLifecycle && evalOp && (
            <div className="border border-solid border-white/14 bg-[#171717] px-4 py-2.5 font-geist text-[12.5px] text-white/65">
              Read-only role (<span className="font-geist-mono text-cyan-300">{permissions.role}</span>): Operator or Approver permissions are required to trigger candidate verification or quality-gate evaluations.
            </div>
          )}

          {(jobState === "queued" || jobState === "running") && (
            <div
              role="status"
              className="console-panel flex flex-wrap items-center justify-between gap-3 border border-solid border-cyan-400/45 bg-cyan-500/[0.08] px-4 py-3"
            >
              <div className="flex items-center gap-2.5">
                <Loader2 className="size-4 animate-spin text-cyan-300" aria-hidden="true" />
                <span className="font-geist text-[13px] text-white">
                  Evaluation job {knownJobId ? `(${knownJobId}) ` : ""}is currently{" "}
                  <strong className="font-geist-mono uppercase text-cyan-300">{jobState}</strong>
                </span>
              </div>
              <button
                type="button"
                onClick={() => {
                  jobPollQuery.refetch();
                  detailQ.refetch();
                }}
                className="inline-flex h-8 cursor-pointer items-center gap-1.5 border border-solid border-white/25 px-3 font-geist text-[12px] text-white/85 hover:border-cyan-400/50"
              >
                <RefreshCw className="size-3.5" aria-hidden="true" />
                <span>Refresh Status</span>
              </button>
            </div>
          )}

          {detailQ.isLoading ? (
            <LoadingSkeleton rows={6} />
          ) : !candidate ? (
            <EmptyState
              title="Candidate record not found"
              description={`No candidate metadata was returned by the backend for ${decodedId}.`}
            />
          ) : (
            <>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 desktop-sm:grid-cols-4">
                <MetricCard label="Candidate ID" value={decodedId} accent />
                <MetricCard label="Verification Status" value={verificationRaw} />
                <MetricCard
                  label="Gate Decision"
                  value={strictGateDecision}
                  sublabel={`Backend raw: ${gateRaw}`}
                />
                <MetricCard
                  label="Created"
                  value={formatTimestamp(candidate.created_at ?? candidate.createdAt).slice(0, 10)}
                />
              </div>

              {failureReasons.length > 0 && (
                <div
                  role="alert"
                  className="border border-solid border-[#DC2626]/45 bg-[#DC2626]/10 p-4"
                >
                  <p className="font-geist text-[13px] font-medium text-[#FCA5A5]">
                    Validation & Quality-Gate Failure Diagnostics
                  </p>
                  <ul className="mt-2 list-disc space-y-1 pl-5 font-geist text-[13px] text-white/85">
                    {failureReasons.map((reason, i) => (
                      <li key={i}>{reason}</li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Tab Navigation */}
              <div
                role="tablist"
                aria-label="Candidate inspection sections"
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
                <div className="space-y-6">
                  <KeyValueTable
                    title="Candidate Overview"
                    entries={[
                      { key: "candidate_id", value: decodedId, mono: true },
                      {
                        key: "model",
                        value:
                          modelIdRef !== "—" ? (
                            <Link
                              to={`/console/models/${encodeURIComponent(modelIdRef)}`}
                              className="text-cyan-300 hover:underline"
                            >
                              {modelIdRef}
                            </Link>
                          ) : (
                            "—"
                          ),
                      },
                      {
                        key: "source_run",
                        value:
                          runIdRef !== "—" && expIdRef !== "—" ? (
                            <Link
                              to={`/console/experiments/${encodeURIComponent(expIdRef)}/runs/${encodeURIComponent(runIdRef)}`}
                              className="text-cyan-300 hover:underline"
                            >
                              {runIdRef}
                            </Link>
                          ) : (
                            runIdRef
                          ),
                        mono: true,
                      },
                      { key: "sha256_digest", value: sha256, mono: true },
                      {
                        key: "opaque_artifact_ref",
                        value: opaqueArtifactRef ?? "Masked / Backend managed",
                        mono: true,
                      },
                      {
                        key: "created_at",
                        value: formatTimestamp(candidate.created_at ?? candidate.createdAt),
                        mono: true,
                      },
                      {
                        key: "created_by",
                        value: readField(candidate, "created_by", "author", "submitted_by"),
                      },
                    ]}
                  />

                  {manifestQ.data?.data && (
                    <KeyValueTable
                      title="Candidate Manifest Summary"
                      entries={Object.entries(manifestQ.data.data as GenericRecord).map(
                        ([k, v]) => ({
                          key: k,
                          value: typeof v === "object" ? JSON.stringify(v) : String(v ?? "—"),
                          mono: true,
                        }),
                      )}
                    />
                  )}
                </div>
              )}

              {activeTab === "verification" && (
                <div className="space-y-4">
                  <div className="console-panel flex flex-wrap items-center justify-between gap-3 border border-solid border-white/16 p-4">
                    <div>
                      <p className="font-geist text-[13px] font-medium text-white">
                        Overall Verification Status
                      </p>
                      <p className="font-geist text-[12px] text-white/55">
                        Integrity verification checks artifact SHA-256 checksums, tensor schemas, and candidate manifests.
                      </p>
                    </div>
                    <StatusIndicator value={verificationRaw} showRaw />
                  </div>

                  <VerificationChecklist checks={verificationChecks} />
                </div>
              )}

              {activeTab === "gates" && (
                <div className="space-y-5">
                  <div className="console-panel flex flex-wrap items-center justify-between gap-3 border border-solid border-white/16 p-4">
                    <div>
                      <p className="font-geist text-[13px] font-medium text-white">
                        Quality Gate Decision:{" "}
                        <span className="font-geist-mono text-cyan-300">{strictGateDecision}</span>
                      </p>
                      <p className="font-geist text-[12px] text-white/55">
                        PASS is displayed strictly when explicitly returned by the Control Plane evaluation engine.
                      </p>
                    </div>
                    <StatusIndicator value={gateRaw} showRaw />
                  </div>

                  {gateResults.length === 0 ? (
                    <EmptyState
                      title="No quality-gate results recorded"
                      description="No individual threshold checks were returned by the backend evaluation report for this candidate."
                    />
                  ) : (
                    <div className="grid grid-cols-1 gap-3 desktop-sm:grid-cols-2">
                      {gateResults.map((gate, i) => (
                        <GateResultCard key={`${gate.name}-${i}`} gate={gate} />
                      ))}
                    </div>
                  )}

                  <section className="space-y-3">
                    <h3 className="font-gemunu text-[20px] font-medium text-white">
                      Evaluation Reports & Candidate Artifacts
                    </h3>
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
                            { candidate_id: decodedId },
                            typeof art.raw.download_url === "string"
                              ? art.raw.download_url
                              : undefined,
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
                </div>
              )}
            </>
          )}

          <ConfirmationDialog
            open={confirmOpen}
            title="Confirm Candidate Quality Evaluation"
            description={`Trigger ${evalOp?.method} ${evalOp?.path} for candidate ${decodedId}? This executes server-side verification and quality-gate evaluation against configured thresholds.`}
            confirmLabel="Run Evaluation"
            pending={actionMutation.isPending}
            onCancel={() => setConfirmOpen(false)}
            onConfirm={() => {
              if (evalOp) triggerEvaluation(evalOp, `Evaluate candidate ${decodedId}`);
            }}
          />
        </>
      )}
    </div>
  );
};
