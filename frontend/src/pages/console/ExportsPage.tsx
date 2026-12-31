import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight, Download, PackagePlus } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import {
  downloadBackendArtifact,
  formatTimestamp,
  readField,
  useBackendAction,
  useBackendCollection,
} from "@/hooks/useBackendCollection";
import {
  ApiErrorBanner,
  ConfirmActionDialog,
  ConsoleDataTable,
  EndpointGapState,
  JsonViewer,
  PageHeader,
  StatusBadge,
  TableSkeleton,
} from "@/components/console/console-ui";
import type { GenericRecord } from "@/types/console";

export const ExportsPage = () => {
  const { config, capabilities, permissions, pushNotice } = useConsoleEnvironment();
  const listOp = capabilities.bindings.exports.list;
  const createOp =
    capabilities.bindings.exports.actions.create ??
    capabilities.bindings.exports.actions.onnx ??
    capabilities.bindings.releases.actions.export;
  const downloadOp =
    capabilities.bindings.exports.actions.download ??
    capabilities.bindings.artifacts.actions.download;
  const retryOp = capabilities.bindings.exports.actions.retry;

  const listQuery = useBackendCollection("exports", listOp);
  const actionMutation = useBackendAction(["exports", "artifacts", "jobs"]);

  const [selected, setSelected] = useState<GenericRecord | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [releaseIdInput, setReleaseIdInput] = useState("");
  const [createBody, setCreateBody] = useState('{\n  "format": "onnx"\n}');
  const [parseError, setParseError] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<Error | null>(null);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const [confirmRetry, setConfirmRetry] = useState(false);

  const selectedId = selected ? readField(selected, "id", "export_id", "artifact_id") : undefined;
  const canCreate = Boolean(
    createOp &&
      createOp.method === "POST" &&
      permissions.canOperateLifecycle,
  );
  const createRequiresReleaseParam = Boolean(
    createOp && /\{(?:release_id|id)\}/.test(createOp.path),
  );

  useEffect(() => {
    if (!createOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !actionMutation.isPending) setCreateOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [createOpen, actionMutation.isPending]);

  const handleCreate = async () => {
    if (!createOp) return;
    setParseError(null);
    let body: unknown;
    try {
      body = createBody.trim() ? JSON.parse(createBody) : undefined;
    } catch {
      setParseError("Export payload must be valid JSON matching the OpenAPI request schema.");
      return;
    }

    const pathParams: Record<string, string> = {};
    if (createRequiresReleaseParam) {
      if (!releaseIdInput.trim()) {
        setParseError("Enter a target release ID required by this export endpoint.");
        return;
      }
      pathParams.release_id = releaseIdInput.trim();
      pathParams.id = releaseIdInput.trim();
    }

    try {
      await actionMutation.mutateAsync({
        op: createOp,
        pathParams: Object.keys(pathParams).length > 0 ? pathParams : undefined,
        body,
        actionLabel: "Start ONNX export",
      });
      setCreateOpen(false);
      setReleaseIdInput("");
    } catch {
      // Error surfaced via actionMutation.error banner inside the modal
    }
  };

  const handleDownload = async (record: GenericRecord) => {
    const id = readField(record, "artifact_id", "export_id", "id");
    const filename = readField(record, "filename", "name", "artifact_name");
    const safeFile = filename !== "—" ? filename : `${id}.onnx`;
    const directUrl =
      typeof record.download_url === "string"
        ? record.download_url
        : typeof record.url === "string"
          ? record.url
          : undefined;

    setDownloadingId(id);
    setDownloadError(null);
    try {
      await downloadBackendArtifact(
        downloadOp,
        id,
        safeFile,
        { export_id: id },
        directUrl,
        { refreshPath: capabilities.auth.refresh?.path },
      );
      pushNotice({ kind: "success", title: "Export downloaded", detail: safeFile });
    } catch (err) {
      const e = err instanceof Error ? err : new Error("Export download failed.");
      setDownloadError(e);
      pushNotice({ kind: "error", title: "Export download failed", detail: e.message });
    } finally {
      setDownloadingId(null);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Exports"
        description="Manage ONNX export jobs, verify artifact checksums, and securely download exported packages from the Control Plane."
        lastUpdated={listQuery.data?.fetchedAt}
        actions={
          <>
            <Link
              to="/console/releases"
              className="inline-flex h-[40px] items-center gap-1.5 border border-solid border-white/25 px-3.5 font-geist text-[13px] font-medium text-white hover:border-cyan-400/60 whitespace-nowrap"
            >
              <span>Releases</span>
              <ArrowUpRight className="size-3.5" aria-hidden="true" />
            </Link>
            {canCreate && (
              <button
                type="button"
                onClick={() => setCreateOpen(true)}
                className="inline-flex h-[40px] cursor-pointer items-center gap-2 border border-solid border-cyan-400/60 bg-cyan-400 px-4 font-geist text-[13px] font-medium text-[#111418] hover:opacity-90 whitespace-nowrap"
              >
                <PackagePlus className="size-3.5" aria-hidden="true" />
                <span>Create Export</span>
              </button>
            )}
          </>
        }
      />

      {!capabilities.sections.exports.supported ? (
        <EndpointGapState
          featureName="ONNX Exports"
          reason={capabilities.sections.exports.reason}
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <>
          <ApiErrorBanner error={listQuery.error ?? downloadError} onRetry={() => listQuery.refetch()} />

          {!listOp ? (
            <div className="console-panel border border-solid border-white/16 p-5 font-geist text-[13px] text-white/70">
              Export listing endpoint (GET /exports) is not exposed in the connected OpenAPI specification, though an export action (<span className="font-geist-mono text-cyan-300">{createOp?.method} {createOp?.path}</span>) was discovered.
            </div>
          ) : listQuery.isLoading ? (
            <TableSkeleton rows={5} />
          ) : (
            <ConsoleDataTable
              rows={listQuery.data?.items ?? []}
              getRowKey={(r, i) => readField(r, "export_id", "id") + i}
              searchPlaceholder="Filter exports by ID, release, format, or status..."
              onSelectRow={setSelected}
              emptyTitle="No exports recorded"
              emptyDescription="Create an ONNX export from a signed release to package it for deployment."
              columns={[
                {
                  key: "id",
                  header: "Export ID",
                  mono: true,
                  render: (r) => readField(r, "export_id", "id"),
                },
                {
                  key: "release",
                  header: "Release / Model",
                  mono: true,
                  render: (r) => readField(r, "release_id", "model_id", "version"),
                },
                {
                  key: "format",
                  header: "Format",
                  mono: true,
                  render: (r) => readField(r, "format", "export_format", "target"),
                },
                {
                  key: "status",
                  header: "Status",
                  render: (r) => <StatusBadge value={readField(r, "status", "state")} />,
                },
                {
                  key: "sha256",
                  header: "SHA-256",
                  mono: true,
                  render: (r) => {
                    const hash = readField(r, "sha256", "checksum", "digest");
                    return hash === "—" ? "—" : `${hash.slice(0, 12)}…`;
                  },
                },
                {
                  key: "created_at",
                  header: "Created",
                  mono: true,
                  render: (r) => formatTimestamp(r.created_at ?? r.createdAt),
                },
              ]}
            />
          )}

          {selected && selectedId && selectedId !== "—" && (
            <div className="console-panel space-y-4 border border-solid border-white/22 p-5">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-solid border-white/14 pb-3">
                <h2 className="font-gemunu text-[21px] font-medium text-white">
                  Export Detail · {selectedId}
                </h2>
                <div className="flex flex-wrap items-center gap-2">
                  {(downloadOp ||
                    (typeof selected.download_url === "string" &&
                      /^https?:\/\//i.test(selected.download_url))) && (
                    <button
                      type="button"
                      disabled={downloadingId === selectedId}
                      onClick={() => {
                        void handleDownload(selected);
                      }}
                      className="inline-flex h-[40px] cursor-pointer items-center gap-1.5 border border-solid border-cyan-400/55 bg-cyan-500/[0.12] px-3.5 font-geist text-[12.5px] font-medium text-cyan-100 hover:bg-cyan-500/[0.2] disabled:opacity-50"
                    >
                      <Download className="size-3.5" aria-hidden="true" />
                      <span>{downloadingId === selectedId ? "Downloading..." : "Download Artifact"}</span>
                    </button>
                  )}
                  {retryOp && permissions.canOperateLifecycle && (
                    <button
                      type="button"
                      onClick={() => setConfirmRetry(true)}
                      className="inline-flex h-[40px] cursor-pointer items-center border border-solid border-white/25 px-3.5 font-geist text-[12.5px] font-medium text-white hover:border-white/60"
                    >
                      Retry Export
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setSelected(null)}
                    className="inline-flex h-[40px] cursor-pointer items-center border border-solid border-white/16 px-3.5 font-geist text-[12.5px] text-white/65 hover:text-white"
                  >
                    Close
                  </button>
                </div>
              </div>
              <JsonViewer title="Export Manifest" value={selected} />
            </div>
          )}

          {createOpen && createOp && (
            <div
              role="dialog"
              aria-modal="true"
              aria-label="Create ONNX export"
              onClick={(e) => {
                if (e.target === e.currentTarget && !actionMutation.isPending) setCreateOpen(false);
              }}
              className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
            >
              <div className="w-full max-w-[500px] space-y-4 border border-solid border-white/22 bg-[#1c1c1c] p-6">
                <h2 className="font-gemunu text-[22px] font-medium text-white">Create ONNX Export</h2>
                <p className="font-geist text-[12.5px] text-white/60">
                  Dispatches <span className="font-geist-mono text-cyan-300">{createOp.method} {createOp.path}</span>.
                </p>
                {createRequiresReleaseParam && (
                  <div className="space-y-1.5">
                    <label htmlFor="export-release-id" className="block font-geist text-[12.5px] text-white/80">
                      Release ID
                    </label>
                    <input
                      id="export-release-id"
                      type="text"
                      value={releaseIdInput}
                      onChange={(e) => setReleaseIdInput(e.target.value)}
                      placeholder="rel-..."
                      className="h-[40px] w-full border border-solid border-white/16 bg-[#141414] px-3 font-geist-mono text-[12.5px] text-white"
                    />
                  </div>
                )}
                <div className="space-y-1.5">
                  <label htmlFor="export-json-body" className="block font-geist text-[12.5px] text-white/80">
                    Request Payload (JSON)
                  </label>
                  <textarea
                    id="export-json-body"
                    rows={6}
                    value={createBody}
                    onChange={(e) => setCreateBody(e.target.value)}
                    className="w-full border border-solid border-white/16 bg-[#141414] p-3 font-geist-mono text-[12px] text-white"
                  />
                </div>
                {parseError && (
                  <p role="alert" className="font-geist text-[12px] text-[#FCA5A5]">{parseError}</p>
                )}
                <ApiErrorBanner error={actionMutation.error} />
                <div className="flex justify-end gap-2.5">
                  <button
                    type="button"
                    onClick={() => setCreateOpen(false)}
                    className="inline-flex h-[40px] cursor-pointer items-center border border-solid border-white/20 px-4 font-geist text-[13px] text-white/80"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    disabled={actionMutation.isPending}
                    onClick={() => {
                      void handleCreate();
                    }}
                    className="inline-flex h-[40px] cursor-pointer items-center border border-solid border-cyan-400/60 bg-cyan-400 px-4 font-geist text-[13px] font-medium text-[#111418] disabled:opacity-50"
                  >
                    {actionMutation.isPending ? "Starting..." : "Start Export"}
                  </button>
                </div>
              </div>
            </div>
          )}

          <ConfirmActionDialog
            open={confirmRetry}
            title={`Retry export ${selectedId ?? ""}`}
            description={`Submit ${retryOp?.method ?? "POST"} ${retryOp?.path ?? ""} to re-run this export?`}
            confirmLabel="Retry Export"
            pending={actionMutation.isPending}
            onCancel={() => setConfirmRetry(false)}
            onConfirm={async () => {
              if (!retryOp || !selectedId || selectedId === "—") return;
              try {
                await actionMutation.mutateAsync({
                  op: retryOp,
                  pathParams: { export_id: selectedId, id: selectedId },
                  actionLabel: `Retry export ${selectedId}`,
                });
                setConfirmRetry(false);
              } catch {
                setConfirmRetry(false);
              }
            }}
          />
        </>
      )}
    </div>
  );
};
