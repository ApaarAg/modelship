/* eslint-disable */
import { useState } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import {
  formatTimestamp,
  readField,
  useBackendAction,
  useBackendCollection,
  useBackendDetail,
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
import type { GenericRecord, OpenApiOperation } from "@/types/console";

export const ReleasesPage = () => {
  const { config, capabilities, permissions } = useConsoleEnvironment();
  const listOp = capabilities.bindings.releases.list;
  const detailOp = capabilities.bindings.releases.detail;
  const createOp = capabilities.bindings.releases.actions.create;
  const signOp = capabilities.bindings.releases.actions.sign;
  const verifyOp = capabilities.bindings.releases.actions.verify;
  const approveOp =
    capabilities.bindings.releases.actions.approve ??
    capabilities.bindings.promotions.actions.approve;
  const promoteOp = capabilities.bindings.releases.actions.promote;
  const exportOp = capabilities.bindings.releases.actions.export;
  const revokeOp = capabilities.bindings.releases.actions.revoke;
  const rollbackOp = capabilities.bindings.releases.actions.rollback;

  const listQuery = useBackendCollection("releases", listOp);
  const actionMutation = useBackendAction(["releases"], ["release-detail"]);
  const [selected, setSelected] = useState<GenericRecord | null>(null);
  const [createJson, setCreateJson] = useState('{\n  "candidate_id": "",\n  "version": "1.0.0"\n}');
  const [createOpen, setCreateOpen] = useState(false);
  const [createParseError, setCreateParseError] = useState<string | null>(null);

  const [pendingDialog, setPendingDialog] = useState<{
    op: OpenApiOperation;
    title: string;
    description: string;
    confirmLabel: string;
    destructive?: boolean;
  } | null>(null);

  const selectedId = selected ? readField(selected, "id", "release_id") : undefined;
  const detailQuery = useBackendDetail(
    "release-detail",
    detailOp,
    selectedId && selectedId !== "—" ? selectedId : undefined,
  );
  const activeDetail = detailQuery.data?.data ?? selected;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Releases"
        description="Inspect immutable signed releases, cryptographic provenance receipts, promotion history, and authorization gates. Signing keys stay strictly server-side."
        lastUpdated={listQuery.data?.fetchedAt}
        actions={
          createOp && permissions.canApproveReleases ? (
            <button
              type="button"
              onClick={() => setCreateOpen((v) => !v)}
              className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-[#d9d9d9] bg-[#d9d9d9] px-4 font-geist text-[13px] font-medium text-[#232323] hover:opacity-90 whitespace-nowrap"
            >
              {createOpen ? "Close Release Form" : "Create Release"}
            </button>
          ) : undefined
        }
      />

      {!capabilities.sections.releases.supported ? (
        <EndpointGapState
          featureName="Releases"
          reason={capabilities.sections.releases.reason}
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <>
          {createOpen && createOp && (
            <div className="space-y-3 border border-solid border-white/22 bg-[#1a1a1a] p-5">
              <div className="flex items-center justify-between">
                <h2 className="font-gemunu text-[20px] font-medium text-white">
                  Create Release ({createOp.method} {createOp.path})
                </h2>
              </div>
              <textarea
                value={createJson}
                onChange={(e) => {
                  setCreateJson(e.target.value);
                  if (createParseError) setCreateParseError(null);
                }}
                rows={5}
                aria-label="Release creation JSON payload"
                className="w-full border border-solid border-white/16 bg-[#141414] p-3 font-geist-mono text-[12.5px] text-white focus-visible:outline-2 focus-visible:outline-white"
              />
              {createParseError && (
                <p role="alert" className="font-geist text-[12px] text-[#FCA5A5]">
                  {createParseError}
                </p>
              )}
              <ApiErrorBanner error={actionMutation.error} />
              <button
                type="button"
                disabled={actionMutation.isPending}
                onClick={async () => {
                  let parsed: unknown;
                  try {
                    parsed = JSON.parse(createJson);
                  } catch {
                    setCreateParseError("Release payload must be valid JSON matching the API schema.");
                    return;
                  }
                  setCreateParseError(null);
                  try {
                    await actionMutation.mutateAsync({
                      op: createOp,
                      body: parsed,
                      actionLabel: "Create release",
                    });
                    setCreateOpen(false);
                  } catch {
                    // Surfaced via actionMutation.error banner
                  }
                }}
                className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-[#d9d9d9] bg-[#d9d9d9] px-4 font-geist text-[13px] font-medium text-[#232323] disabled:opacity-50"
              >
                {actionMutation.isPending ? "Creating..." : "Submit Release"}
              </button>
            </div>
          )}

          <ApiErrorBanner error={listQuery.error} onRetry={() => listQuery.refetch()} />

          {listQuery.isLoading ? (
            <TableSkeleton rows={6} />
          ) : (
            <ConsoleDataTable
              rows={listQuery.data?.items ?? []}
              getRowKey={(r, i) => readField(r, "id", "release_id") + i}
              searchPlaceholder="Filter releases by ID, model, version, or state..."
              onSelectRow={setSelected}
              emptyTitle="No releases created"
              emptyDescription="Verify a candidate and create a release record to manage signing and promotion."
              cliHint="modelship release create --candidate cand_104 --version 2.4.0"
              columns={[
                {
                  key: "id",
                  header: "Release ID",
                  mono: true,
                  render: (r) => readField(r, "id", "release_id"),
                },
                {
                  key: "model",
                  header: "Model",
                  render: (r) => readField(r, "model_name", "model_id", "model"),
                },
                {
                  key: "version",
                  header: "Version",
                  mono: true,
                  render: (r) => readField(r, "version", "release_version"),
                },
                {
                  key: "state",
                  header: "State",
                  render: (r) => (
                    <StatusBadge value={readField(r, "state", "release_state", "status")} />
                  ),
                },
                {
                  key: "signature",
                  header: "Signature",
                  render: (r) => (
                    <StatusBadge value={readField(r, "signature_status", "signed")} />
                  ),
                },
                {
                  key: "verification",
                  header: "Verification",
                  render: (r) => (
                    <StatusBadge value={readField(r, "verification_result", "verified")} />
                  ),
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

          {activeDetail && selectedId && selectedId !== "—" && (
            <div className="space-y-4 border border-solid border-white/22 bg-[#1a1a1a] p-5">
              <div className="flex flex-col gap-3 border-b border-solid border-white/14 pb-4 desktop-sm:flex-row desktop-sm:items-center desktop-sm:justify-between">
                <div>
                  <h2 className="font-gemunu text-[22px] font-medium text-white">
                    Release Detail · {selectedId}
                  </h2>
                  <p className="font-geist text-[12.5px] text-white/55">
                    Server-side release manifest, SHA-256 digest, cryptographic receipt, trust chain,
                    promotion log, and deployment bindings.
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {verifyOp && permissions.canOperateLifecycle && (
                    <button
                      type="button"
                      onClick={() =>
                        setPendingDialog({
                          op: verifyOp,
                          title: "Verify Release Signature & Manifest",
                          description: `Invoke ${verifyOp.method} ${verifyOp.path} for release ${selectedId}?`,
                          confirmLabel: "Verify Release",
                        })
                      }
                      className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-white/25 px-3.5 font-geist text-[12.5px] font-medium text-white hover:border-white/60 whitespace-nowrap"
                    >
                      Verify
                    </button>
                  )}

                  {signOp && permissions.canApproveReleases && (
                    <button
                      type="button"
                      onClick={() =>
                        setPendingDialog({
                          op: signOp,
                          title: "Sign Release",
                          description: `Request server-side cryptographic signing for release ${selectedId}? Private keys remain strictly inside the Control Plane.`,
                          confirmLabel: "Sign Release",
                        })
                      }
                      className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-[#d9d9d9] bg-[#d9d9d9] px-3.5 font-geist text-[12.5px] font-medium text-[#232323] hover:opacity-90 whitespace-nowrap"
                    >
                      Sign
                    </button>
                  )}

                  {approveOp && permissions.canApproveReleases && (
                    <button
                      type="button"
                      onClick={() =>
                        setPendingDialog({
                          op: approveOp,
                          title: "Approve Release",
                          description: `Approve release ${selectedId} via ${approveOp.method} ${approveOp.path}?`,
                          confirmLabel: "Approve Release",
                        })
                      }
                      className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-cyan-400/55 bg-cyan-500/[0.12] px-3.5 font-geist text-[12.5px] font-medium text-cyan-100 hover:bg-cyan-500/[0.2] whitespace-nowrap"
                    >
                      Approve
                    </button>
                  )}

                  {promoteOp && permissions.canApproveReleases && (
                    <button
                      type="button"
                      onClick={() =>
                        setPendingDialog({
                          op: promoteOp,
                          title: "Promote Release",
                          description: `Authorize promotion of release ${selectedId} via ${promoteOp.method} ${promoteOp.path}?`,
                          confirmLabel: "Promote Release",
                        })
                      }
                      className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-white/35 px-3.5 font-geist text-[12.5px] font-medium text-white hover:border-white/70 whitespace-nowrap"
                    >
                      Promote
                    </button>
                  )}

                  {exportOp && permissions.canOperateLifecycle && (
                    <button
                      type="button"
                      onClick={() =>
                        setPendingDialog({
                          op: exportOp,
                          title: "Export Release to ONNX",
                          description: `Dispatch ONNX export for release ${selectedId} via ${exportOp.method} ${exportOp.path}?`,
                          confirmLabel: "Start Export",
                        })
                      }
                      className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-white/25 px-3.5 font-geist text-[12.5px] font-medium text-white/90 hover:border-cyan-400/60 whitespace-nowrap"
                    >
                      Export ONNX
                    </button>
                  )}

                  {revokeOp && permissions.canApproveReleases && (
                    <button
                      type="button"
                      onClick={() =>
                        setPendingDialog({
                          op: revokeOp,
                          title: "Revoke Release",
                          description: `Revoking release ${selectedId} blocks any further promotion or deployment. This action is audited by the Control Plane.`,
                          confirmLabel: "Revoke Release",
                          destructive: true,
                        })
                      }
                      className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-[#DC2626]/60 px-3.5 font-geist text-[12.5px] font-medium text-[#FCA5A5] hover:bg-[#DC2626]/15 whitespace-nowrap"
                    >
                      Revoke
                    </button>
                  )}

                  {rollbackOp && permissions.canApproveReleases && (
                    <button
                      type="button"
                      onClick={() =>
                        setPendingDialog({
                          op: rollbackOp,
                          title: "Rollback Authorization",
                          description: `Inspect/invoke rollback authorization for release ${selectedId}?`,
                          confirmLabel: "Submit Rollback Check",
                        })
                      }
                      className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-white/25 px-3.5 font-geist text-[12.5px] font-medium text-white/85 hover:border-white/55 whitespace-nowrap"
                    >
                      Rollback Auth
                    </button>
                  )}

                  <Link
                    to="/console/exports"
                    className="inline-flex h-[40px] items-center gap-1 border border-solid border-white/20 px-3 font-geist text-[12.5px] text-white/80 hover:border-cyan-400/50 whitespace-nowrap"
                  >
                    <span>Exports</span>
                    <ArrowUpRight className="size-3.5" aria-hidden="true" />
                  </Link>

                  <button
                    type="button"
                    onClick={() => setSelected(null)}
                    className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-white/16 px-3.5 font-geist text-[12.5px] text-white/65 hover:text-white"
                  >
                    Close
                  </button>
                </div>
              </div>

              {!permissions.canApproveReleases && (
                <p className="font-geist text-[12px] text-white/55">
                  Signing, promotion, and revocation require an authenticated Approver or Admin role.
                </p>
              )}

              <ApiErrorBanner error={detailQuery.error ?? actionMutation.error} />

              <div className="grid grid-cols-1 gap-4 desktop-sm:grid-cols-2">
                <JsonViewer
                  title="Release Manifest, SHA-256 & Signed Receipt"
                  value={{
                    artifact_sha256: activeDetail.artifact_sha256 ?? activeDetail.sha256,
                    manifest: activeDetail.manifest,
                    signed_receipt: activeDetail.signed_receipt ?? activeDetail.receipt,
                    signature_verification:
                      activeDetail.signature_verification ?? activeDetail.verification_result,
                  }}
                />
                <JsonViewer
                  title="Trust Information, Promotion History, Revocation & Deployments"
                  value={{
                    trust: activeDetail.trust ?? activeDetail.trust_info,
                    promotion_history: activeDetail.promotion_history ?? activeDetail.promotions,
                    revocation: activeDetail.revocation ?? activeDetail.revoked_at,
                    deployments: activeDetail.deployments ?? activeDetail.deployment_ids,
                  }}
                />
              </div>
            </div>
          )}

          <ConfirmActionDialog
            open={Boolean(pendingDialog)}
            title={pendingDialog?.title ?? ""}
            description={pendingDialog?.description ?? ""}
            confirmLabel={pendingDialog?.confirmLabel}
            destructive={pendingDialog?.destructive}
            pending={actionMutation.isPending}
            onCancel={() => setPendingDialog(null)}
            onConfirm={async () => {
              if (!pendingDialog || !selectedId || selectedId === "—") return;
              try {
                await actionMutation.mutateAsync({
                  op: pendingDialog.op,
                  pathParams: { release_id: selectedId, id: selectedId },
                  actionLabel: pendingDialog.title,
                });
                setPendingDialog(null);
              } catch {
                setPendingDialog(null);
              }
            }}
          />
        </>
      )}
    </div>
  );
};
