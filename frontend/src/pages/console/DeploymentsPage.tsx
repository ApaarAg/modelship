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

export const DeploymentsPage = () => {
  const { config, capabilities, permissions } = useConsoleEnvironment();
  const listOp = capabilities.bindings.deployments.list;
  const detailOp = capabilities.bindings.deployments.detail;
  const packageOp =
    capabilities.bindings.deployments.actions.package ??
    capabilities.bindings.deployments.actions.packages ??
    capabilities.bindings.deployments.actions.create;
  const startOp = capabilities.bindings.deployments.actions.start;
  const stopOp = capabilities.bindings.deployments.actions.stop;
  const healthOp = capabilities.bindings.deployments.actions.health;
  const rollbackOp = capabilities.bindings.deployments.actions.rollback;

  const listQuery = useBackendCollection("deployments", listOp);
  const actionMutation = useBackendAction(
    ["deployments"],
    ["deployment-detail", "deployment-health"],
  );
  const [selected, setSelected] = useState<GenericRecord | null>(null);
  const [packageBody, setPackageBody] = useState('{\n  "release_id": "",\n  "environment": "staging"\n}');
  const [packageOpen, setPackageOpen] = useState(false);
  const [packageParseError, setPackageParseError] = useState<string | null>(null);

  const [pendingAction, setPendingAction] = useState<{
    op: OpenApiOperation;
    title: string;
    description: string;
    confirmLabel: string;
    destructive?: boolean;
  } | null>(null);

  const selectedId = selected ? readField(selected, "id", "deployment_id") : undefined;
  const detailQuery = useBackendDetail(
    "deployment-detail",
    detailOp,
    selectedId && selectedId !== "—" ? selectedId : undefined,
  );
  const healthQuery = useBackendDetail(
    "deployment-health",
    healthOp,
    selectedId && selectedId !== "—" ? selectedId : undefined,
  );

  const activeDetail = detailQuery.data?.data ?? selected;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Deployments"
        description="Manage deployment packages, runtime state, health checks, prediction history, and rollback execution via Control Plane APIs."
        lastUpdated={listQuery.data?.fetchedAt}
        actions={
          packageOp && permissions.canOperateLifecycle ? (
            <button
              type="button"
              onClick={() => setPackageOpen((o) => !o)}
              className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-[#d9d9d9] bg-[#d9d9d9] px-4 font-geist text-[13px] font-medium text-[#232323] hover:opacity-90 whitespace-nowrap"
            >
              {packageOpen ? "Close Package Form" : "Create Deployment Package"}
            </button>
          ) : undefined
        }
      />

      {!capabilities.sections.deployments.supported ? (
        <EndpointGapState
          featureName="Deployments"
          reason={capabilities.sections.deployments.reason}
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <>
          {packageOpen && packageOp && (
            <div className="space-y-3 border border-solid border-white/22 bg-[#1a1a1a] p-5">
              <h2 className="font-gemunu text-[20px] font-medium text-white">
                Create Deployment Package ({packageOp.method} {packageOp.path})
              </h2>
              <textarea
                value={packageBody}
                onChange={(e) => {
                  setPackageBody(e.target.value);
                  if (packageParseError) setPackageParseError(null);
                }}
                rows={4}
                aria-label="Deployment package JSON payload"
                className="w-full border border-solid border-white/16 bg-[#141414] p-3 font-geist-mono text-[12.5px] text-white"
              />
              {packageParseError && (
                <p role="alert" className="font-geist text-[12px] text-[#FCA5A5]">
                  {packageParseError}
                </p>
              )}
              <ApiErrorBanner error={actionMutation.error} />
              <button
                type="button"
                disabled={actionMutation.isPending}
                onClick={async () => {
                  let parsed: unknown;
                  try {
                    parsed = JSON.parse(packageBody);
                  } catch {
                    setPackageParseError("Deployment package payload must be valid JSON.");
                    return;
                  }
                  setPackageParseError(null);
                  try {
                    await actionMutation.mutateAsync({
                      op: packageOp,
                      body: parsed,
                      actionLabel: "Create deployment package",
                    });
                    setPackageOpen(false);
                  } catch {
                    // Surfaced via actionMutation.error banner
                  }
                }}
                className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-[#d9d9d9] bg-[#d9d9d9] px-4 font-geist text-[13px] font-medium text-[#232323] disabled:opacity-50"
              >
                {actionMutation.isPending ? "Submitting..." : "Create Package"}
              </button>
            </div>
          )}

          <ApiErrorBanner error={listQuery.error} onRetry={() => listQuery.refetch()} />

          {listQuery.isLoading ? (
            <TableSkeleton rows={5} />
          ) : (
            <ConsoleDataTable
              rows={listQuery.data?.items ?? []}
              getRowKey={(r, i) => readField(r, "id", "deployment_id") + i}
              searchPlaceholder="Filter deployments by ID, release, or environment..."
              onSelectRow={setSelected}
              emptyTitle="No deployments found"
              emptyDescription="Package a verified, signed release and start a serving deployment."
              cliHint="modelship deploy v2.4.0 --env staging"
              columns={[
                {
                  key: "id",
                  header: "Deployment ID",
                  mono: true,
                  render: (r) => readField(r, "id", "deployment_id"),
                },
                {
                  key: "release_id",
                  header: "Release ID",
                  mono: true,
                  render: (r) => readField(r, "release_id"),
                },
                {
                  key: "environment",
                  header: "Environment",
                  render: (r) => readField(r, "environment", "env"),
                },
                {
                  key: "state",
                  header: "State",
                  render: (r) => (
                    <StatusBadge value={readField(r, "state", "deployment_state", "status")} />
                  ),
                },
                {
                  key: "package",
                  header: "Package",
                  mono: true,
                  render: (r) => readField(r, "package_id", "package_uri", "package"),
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
                    Deployment Detail · {selectedId}
                  </h2>
                  <p className="font-geist text-[12.5px] text-white/55">
                    Runtime configuration, live health response, package manifest, and history.
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {healthOp && (
                    <button
                      type="button"
                      onClick={() => healthQuery.refetch()}
                      className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-white/25 px-3.5 font-geist text-[12.5px] font-medium text-white hover:border-white/60 whitespace-nowrap"
                    >
                      Check Health
                    </button>
                  )}

                  {startOp && permissions.canOperateLifecycle && (
                    <button
                      type="button"
                      onClick={() =>
                        setPendingAction({
                          op: startOp,
                          title: "Start Deployment",
                          description: `Start serving traffic for deployment ${selectedId}?`,
                          confirmLabel: "Start Deployment",
                        })
                      }
                      className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-[#d9d9d9] bg-[#d9d9d9] px-3.5 font-geist text-[12.5px] font-medium text-[#232323] hover:opacity-90 whitespace-nowrap"
                    >
                      Start
                    </button>
                  )}

                  {stopOp && permissions.canOperateLifecycle && (
                    <button
                      type="button"
                      onClick={() =>
                        setPendingAction({
                          op: stopOp,
                          title: "Stop Deployment",
                          description: `Stop deployment ${selectedId}? Active prediction traffic to this endpoint will halt.`,
                          confirmLabel: "Stop Deployment",
                          destructive: true,
                        })
                      }
                      className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-[#DC2626]/60 px-3.5 font-geist text-[12.5px] font-medium text-[#FCA5A5] hover:bg-[#DC2626]/15 whitespace-nowrap"
                    >
                      Stop
                    </button>
                  )}

                  {rollbackOp && permissions.canApproveReleases && (
                    <button
                      type="button"
                      onClick={() =>
                        setPendingAction({
                          op: rollbackOp,
                          title: "Execute Rollback",
                          description: `Revert deployment ${selectedId} back to the previous signed release revision?`,
                          confirmLabel: "Authorize Rollback",
                          destructive: true,
                        })
                      }
                      className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-white/35 px-3.5 font-geist text-[12.5px] font-medium text-white hover:border-white/70 whitespace-nowrap"
                    >
                      Rollback
                    </button>
                  )}

                  <Link
                    to="/console/playground"
                    className="inline-flex h-[40px] items-center gap-1 border border-solid border-cyan-400/50 bg-cyan-500/[0.1] px-3 font-geist text-[12.5px] text-cyan-100 hover:bg-cyan-500/[0.18] whitespace-nowrap"
                  >
                    <span>Playground</span>
                    <ArrowUpRight className="size-3.5" aria-hidden="true" />
                  </Link>
                  <Link
                    to="/console/monitoring"
                    className="inline-flex h-[40px] items-center gap-1 border border-solid border-white/20 px-3 font-geist text-[12.5px] text-white/80 hover:border-cyan-400/50 whitespace-nowrap"
                  >
                    <span>Monitoring</span>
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

              <ApiErrorBanner error={detailQuery.error ?? actionMutation.error ?? healthQuery.error} />

              <div className="grid grid-cols-1 gap-4 desktop-sm:grid-cols-2">
                <JsonViewer
                  title="Deployment Manifest, Package & Runtime Info"
                  value={{
                    manifest: activeDetail.manifest ?? activeDetail,
                    model_package: activeDetail.model_package ?? activeDetail.package,
                    runtime: activeDetail.runtime ?? activeDetail.runtime_info,
                  }}
                />
                <JsonViewer
                  title="Health Status, Prediction History & Deployment Records"
                  value={{
                    health: healthQuery.data?.data ?? activeDetail.health ?? activeDetail.health_status,
                    prediction_history: activeDetail.prediction_history ?? activeDetail.predictions,
                    records: activeDetail.records ?? activeDetail.history,
                  }}
                />
              </div>
            </div>
          )}

          <ConfirmActionDialog
            open={Boolean(pendingAction)}
            title={pendingAction?.title ?? ""}
            description={pendingAction?.description ?? ""}
            confirmLabel={pendingAction?.confirmLabel}
            destructive={pendingAction?.destructive}
            pending={actionMutation.isPending}
            onCancel={() => setPendingAction(null)}
            onConfirm={async () => {
              if (!pendingAction || !selectedId || selectedId === "—") return;
              try {
                await actionMutation.mutateAsync({
                  op: pendingAction.op,
                  pathParams: { deployment_id: selectedId, id: selectedId },
                  actionLabel: pendingAction.title,
                });
                setPendingAction(null);
              } catch {
                setPendingAction(null);
              }
            }}
          />
        </>
      )}
    </div>
  );
};
