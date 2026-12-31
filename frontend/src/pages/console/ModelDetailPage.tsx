/* eslint-disable */
import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft, ArrowRight, Boxes, CheckSquare, FlaskConical, PackageCheck } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import {
  downloadBackendArtifact,
  formatTimestamp,
  readField,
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
  StatusIndicator,
} from "@/components/console/workflow-ui";
import { normalizeArtifacts } from "@/services/ml-workflow-helpers";
import type { GenericRecord } from "@/types/console";

const extractArrayField = (source: unknown, ...keys: string[]): GenericRecord[] => {
  if (!source || typeof source !== "object") return [];
  if (Array.isArray(source)) return source as GenericRecord[];
  const obj = source as GenericRecord;
  for (const key of keys) {
    if (Array.isArray(obj[key])) return obj[key] as GenericRecord[];
  }
  return [];
};

export const ModelDetailPage = () => {
  const { modelId } = useParams<{ modelId: string }>();
  const decodedId = modelId ?? "";
  const { config, capabilities, pushNotice } = useConsoleEnvironment();
  const [downloadingId, setDownloadingId] = useState<string | null>(null);

  const detailOp = capabilities.bindings.models.detail;
  const runsSubOp = capabilities.bindings.models.actions.runs;
  const candidatesSubOp = capabilities.bindings.models.actions.candidates;
  const releasesSubOp = capabilities.bindings.models.actions.releases;
  const lineageSubOp = capabilities.bindings.models.actions.lineage;
  const artifactsSubOp = capabilities.bindings.models.actions.artifacts;
  const downloadOp = capabilities.bindings.artifacts.actions.download;

  const params = useMemo(() => ({ model_id: decodedId, id: decodedId }), [decodedId]);
  const detailQuery = useBackendDetail("model-detail", detailOp, decodedId ? params : undefined);
  const runsSubQ = useBackendDetail("model-runs", runsSubOp, decodedId ? params : undefined);
  const candidatesSubQ = useBackendDetail("model-candidates", candidatesSubOp, decodedId ? params : undefined);
  const releasesSubQ = useBackendDetail("model-releases", releasesSubOp, decodedId ? params : undefined);
  const lineageSubQ = useBackendDetail("model-lineage", lineageSubOp, decodedId ? params : undefined);
  const artifactsSubQ = useBackendDetail("model-artifacts", artifactsSubOp, decodedId ? params : undefined);

  const model = detailQuery.data?.data ?? null;

  const associatedRuns = useMemo(() => {
    const sub = extractArrayField(runsSubQ.data?.data, "items", "runs", "data");
    if (sub.length > 0) return sub;
    const lin = extractArrayField(lineageSubQ.data?.data, "runs");
    if (lin.length > 0) return lin;
    return extractArrayField(model, "runs", "associated_runs");
  }, [runsSubQ.data?.data, lineageSubQ.data?.data, model]);

  const candidateHistory = useMemo(() => {
    const sub = extractArrayField(candidatesSubQ.data?.data, "items", "candidates", "data");
    if (sub.length > 0) return sub;
    const lin = extractArrayField(lineageSubQ.data?.data, "candidates");
    if (lin.length > 0) return lin;
    return extractArrayField(model, "candidates", "candidate_history");
  }, [candidatesSubQ.data?.data, lineageSubQ.data?.data, model]);

  const releaseHistory = useMemo(() => {
    const sub = extractArrayField(releasesSubQ.data?.data, "items", "releases", "data");
    if (sub.length > 0) return sub;
    const lin = extractArrayField(lineageSubQ.data?.data, "releases");
    if (lin.length > 0) return lin;
    return extractArrayField(model, "releases", "release_history");
  }, [releasesSubQ.data?.data, lineageSubQ.data?.data, model]);

  const artifacts = useMemo(() => {
    const sub = extractArrayField(artifactsSubQ.data?.data, "items", "artifacts", "data");
    const raw = sub.length > 0 ? sub : model?.artifacts;
    return normalizeArtifacts(raw, Boolean(downloadOp));
  }, [artifactsSubQ.data?.data, model?.artifacts, downloadOp]);

  const deployConfirmed = model?.deployable === true || model?.deployment_eligible === true;

  return (
    <div className="space-y-6">
      <PageHeader
        title={model ? readField(model, "name", "model_name", "id") : `Model · ${decodedId}`}
        description="Registered model metadata, experiment/run provenance, candidate history, release history, and artifact descriptors."
        lastUpdated={detailQuery.data?.fetchedAt}
        actions={
          <Link
            to="/console/models"
            className="inline-flex h-[40px] items-center gap-2 border border-solid border-white/25 px-4 font-geist text-[13px] font-medium text-white hover:border-cyan-400/60 whitespace-nowrap"
          >
            <ArrowLeft className="size-4" aria-hidden="true" />
            <span>Model Registry</span>
          </Link>
        }
      />

      {!capabilities.sections.models.supported || !detailOp ? (
        <EndpointGapState
          featureName="Model Details"
          reason={
            !config.baseUrl
              ? capabilities.sections.models.reason
              : "Connected OpenAPI specification does not expose GET /models/{model_id}."
          }
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <>
          <ErrorPanel error={detailQuery.error} onRetry={() => detailQuery.refetch()} />

          {detailQuery.isLoading ? (
            <LoadingSkeleton rows={6} />
          ) : !model ? (
            <EmptyState
              title="Model record not found"
              description={`The Control Plane API did not return metadata for model ${decodedId}.`}
            />
          ) : (
            <>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 desktop-sm:grid-cols-4">
                <MetricCard label="Model ID" value={decodedId} accent />
                <MetricCard label="Framework" value={readField(model, "framework", "runtime")} />
                <MetricCard
                  label="Architecture"
                  value={readField(model, "architecture", "model_architecture")}
                />
                <MetricCard
                  label="Deployable"
                  value={deployConfirmed ? "Confirmed" : "Via Release Only"}
                  sublabel={deployConfirmed ? "Backend flagged eligible" : "Requires signed release"}
                />
              </div>

              {/* Explicit Lifecycle Lineage Distinction */}
              <section className="console-panel border border-solid border-white/16 p-5">
                <div className="mb-4">
                  <h2 className="font-gemunu text-[22px] font-medium text-white">Model Lineage</h2>
                  <p className="font-geist text-[12.5px] text-white/55">
                    ModelShip separates Experiment Runs (training provenance), Model Records (registry identity), Candidates (verification & quality gates), and Releases (signed deployable packages).
                  </p>
                </div>

                <div className="grid grid-cols-1 gap-3 desktop-sm:grid-cols-[1fr_auto_1fr_auto_1fr_auto_1fr] desktop-sm:items-stretch">
                  {/* Stage 1: Experiment Run */}
                  <div className="border border-solid border-white/14 bg-[#141414] p-3.5">
                    <div className="flex items-center gap-2 font-geist-mono text-[11px] uppercase tracking-[0.06em] text-white/50">
                      <FlaskConical className="size-3.5 text-white/60" aria-hidden="true" />
                      <span>1. Experiment Run</span>
                    </div>
                    <p className="mt-2 font-geist-mono text-[12.5px] text-white">
                      {readField(model, "run_id", "source_run_id")}
                    </p>
                    {typeof (model.experiment_id ?? model.experiment) === "string" && (
                      <Link
                        to={`/console/experiments/${encodeURIComponent(String(model.experiment_id ?? model.experiment))}`}
                        className="mt-1 inline-block font-geist text-[12px] text-cyan-300 hover:underline"
                      >
                        View Experiment →
                      </Link>
                    )}
                  </div>

                  <div className="hidden items-center justify-center desktop-sm:flex">
                    <ArrowRight className="size-4 text-white/30" aria-hidden="true" />
                  </div>

                  {/* Stage 2: Registered Model */}
                  <div className="border border-solid border-cyan-400/50 bg-cyan-500/[0.08] p-3.5">
                    <div className="flex items-center gap-2 font-geist-mono text-[11px] uppercase tracking-[0.06em] text-cyan-200">
                      <Boxes className="size-3.5 text-cyan-300" aria-hidden="true" />
                      <span>2. Model Record</span>
                    </div>
                    <p className="mt-2 font-geist text-[13px] font-medium text-white">
                      {readField(model, "name", "model_name", "id")}
                    </p>
                    <p className="mt-0.5 font-geist-mono text-[11px] text-white/55">
                      Version: {readField(model, "version", "latest_version")}
                    </p>
                  </div>

                  <div className="hidden items-center justify-center desktop-sm:flex">
                    <ArrowRight className="size-4 text-white/30" aria-hidden="true" />
                  </div>

                  {/* Stage 3: Candidates */}
                  <div className="border border-solid border-white/14 bg-[#141414] p-3.5">
                    <div className="flex items-center gap-2 font-geist-mono text-[11px] uppercase tracking-[0.06em] text-white/50">
                      <CheckSquare className="size-3.5 text-white/60" aria-hidden="true" />
                      <span>3. Candidates ({candidateHistory.length})</span>
                    </div>
                    {candidateHistory[0] ? (
                      <Link
                        to={`/console/candidates/${encodeURIComponent(readField(candidateHistory[0], "id", "candidate_id"))}`}
                        className="mt-2 inline-block font-geist-mono text-[12.5px] text-cyan-300 hover:underline"
                      >
                        {readField(candidateHistory[0], "id", "candidate_id")} →
                      </Link>
                    ) : (
                      <p className="mt-2 font-geist text-[12.5px] text-white/50">
                        None submitted
                      </p>
                    )}
                  </div>

                  <div className="hidden items-center justify-center desktop-sm:flex">
                    <ArrowRight className="size-4 text-white/30" aria-hidden="true" />
                  </div>

                  {/* Stage 4: Releases */}
                  <div className="border border-solid border-white/14 bg-[#141414] p-3.5">
                    <div className="flex items-center gap-2 font-geist-mono text-[11px] uppercase tracking-[0.06em] text-white/50">
                      <PackageCheck className="size-3.5 text-white/60" aria-hidden="true" />
                      <span>4. Releases ({releaseHistory.length})</span>
                    </div>
                    {releaseHistory[0] ? (
                      <Link
                        to="/console/releases"
                        className="mt-2 inline-block font-geist-mono text-[12.5px] text-cyan-300 hover:underline"
                      >
                        {readField(releaseHistory[0], "version", "id", "release_id")} →
                      </Link>
                    ) : (
                      <p className="mt-2 font-geist text-[12.5px] text-white/50">
                        No signed release
                      </p>
                    )}
                  </div>
                </div>
              </section>

              <KeyValueTable
                title="Model Metadata"
                entries={[
                  { key: "model_id", value: decodedId, mono: true },
                  { key: "name", value: readField(model, "name", "model_name") },
                  { key: "framework", value: readField(model, "framework", "runtime") },
                  {
                    key: "architecture",
                    value: readField(model, "architecture", "model_architecture"),
                  },
                  { key: "version", value: readField(model, "version", "latest_version"), mono: true },
                  {
                    key: "deployable",
                    value: deployConfirmed
                      ? "Confirmed eligible by backend"
                      : "False (raw model records are not directly deployable)",
                  },
                  {
                    key: "created_at",
                    value: formatTimestamp(model.created_at ?? model.createdAt),
                    mono: true,
                  },
                  {
                    key: "updated_at",
                    value: formatTimestamp(model.updated_at ?? model.updatedAt),
                    mono: true,
                  },
                ]}
              />

              {/* Associated Runs + Candidate History */}
              <div className="grid grid-cols-1 gap-6 desktop-sm:grid-cols-2">
                <section className="space-y-3">
                  <h2 className="font-gemunu text-[22px] font-medium text-white">Associated Runs</h2>
                  {associatedRuns.length === 0 ? (
                    <EmptyState
                      title="No associated runs linked"
                      description="No training runs were included in the model metadata or lineage endpoints."
                    />
                  ) : (
                    <div className="console-panel divide-y divide-white/10 border border-solid border-white/16">
                      {associatedRuns.map((run, idx) => {
                        const rId = readField(run, "run_id", "id");
                        const eId = readField(run, "experiment_id", "experiment");
                        return (
                          <div
                            key={`${rId}-${idx}`}
                            className="flex items-center justify-between gap-3 p-3.5"
                          >
                            <div>
                              {eId !== "—" && rId !== "—" ? (
                                <Link
                                  to={`/console/experiments/${encodeURIComponent(eId)}/runs/${encodeURIComponent(rId)}`}
                                  className="font-geist-mono text-[12.5px] text-cyan-300 hover:underline"
                                >
                                  {rId}
                                </Link>
                              ) : (
                                <span className="font-geist-mono text-[12.5px] text-white">{rId}</span>
                              )}
                              <p className="font-geist-mono text-[11px] text-white/45">
                                {formatTimestamp(run.created_at ?? run.createdAt)}
                              </p>
                            </div>
                            <StatusIndicator value={readField(run, "status", "state")} />
                          </div>
                        );
                      })}
                    </div>
                  )}
                </section>

                <section className="space-y-3">
                  <h2 className="font-gemunu text-[22px] font-medium text-white">
                    Candidate History
                  </h2>
                  {candidateHistory.length === 0 ? (
                    <EmptyState
                      title="No candidates submitted"
                      description="This model has not been submitted as a candidate checkpoint for verification yet."
                    />
                  ) : (
                    <div className="console-panel divide-y divide-white/10 border border-solid border-white/16">
                      {candidateHistory.map((cand, idx) => {
                        const cId = readField(cand, "id", "candidate_id");
                        return (
                          <div
                            key={`${cId}-${idx}`}
                            className="flex items-center justify-between gap-3 p-3.5"
                          >
                            <div>
                              <Link
                                to={`/console/candidates/${encodeURIComponent(cId)}`}
                                className="font-geist-mono text-[12.5px] text-cyan-300 hover:underline"
                              >
                                {cId}
                              </Link>
                              <p className="font-geist-mono text-[11px] text-white/45">
                                {formatTimestamp(cand.created_at ?? cand.createdAt)}
                              </p>
                            </div>
                            <StatusIndicator
                              value={readField(
                                cand,
                                "gate_status",
                                "quality_gate_status",
                                "verification_status",
                              )}
                            />
                          </div>
                        );
                      })}
                    </div>
                  )}
                </section>
              </div>

              {/* Release History */}
              <section className="space-y-3">
                <h2 className="font-gemunu text-[22px] font-medium text-white">Release History</h2>
                {releaseHistory.length === 0 ? (
                  <EmptyState
                    title="No releases linked"
                    description="No immutable signed releases reference this model yet."
                  />
                ) : (
                  <div className="console-panel divide-y divide-white/10 border border-solid border-white/16">
                    {releaseHistory.map((rel, idx) => {
                      const relId = readField(rel, "id", "release_id", "version");
                      return (
                        <div
                          key={`${relId}-${idx}`}
                          className="flex items-center justify-between gap-3 p-3.5"
                        >
                          <div>
                            <Link
                              to="/console/releases"
                              className="font-geist-mono text-[12.5px] text-cyan-300 hover:underline"
                            >
                              {relId}
                            </Link>
                            <p className="font-geist-mono text-[11px] text-white/45">
                              Created: {formatTimestamp(rel.created_at ?? rel.createdAt)}
                            </p>
                          </div>
                          <StatusIndicator value={readField(rel, "status", "signature_status")} />
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>

              <section className="space-y-3">
                <h2 className="font-gemunu text-[22px] font-medium text-white">
                  Available Artifacts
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
                      pushNotice({ kind: "success", title: "Artifact downloaded", detail: art.name });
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
