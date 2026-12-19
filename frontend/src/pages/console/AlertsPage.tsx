import { useState } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import {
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
import type { GenericRecord, OpenApiOperation } from "@/types/console";

export const AlertsPage = () => {
  const { config, capabilities, permissions } = useConsoleEnvironment();
  const listOp = capabilities.bindings.alerts.list;
  const ackOp = capabilities.bindings.alerts.actions.acknowledge;
  const resolveOp = capabilities.bindings.alerts.actions.resolve;

  const listQuery = useBackendCollection("alerts", listOp);
  const actionMutation = useBackendAction(["alerts"]);
  const [selected, setSelected] = useState<GenericRecord | null>(null);
  const [pendingAction, setPendingAction] = useState<{
    op: OpenApiOperation;
    title: string;
    confirmLabel: string;
  } | null>(null);

  const selectedId = selected ? readField(selected, "id", "alert_id") : undefined;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Alerts"
        description="Inspect SLA, latency, and drift alerts emitted by the Control Plane and execute supported acknowledge or resolution actions."
        lastUpdated={listQuery.data?.fetchedAt}
      />

      {!capabilities.sections.alerts.supported ? (
        <EndpointGapState
          featureName="Alerts"
          reason={capabilities.sections.alerts.reason}
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <>
          <ApiErrorBanner error={listQuery.error} onRetry={() => listQuery.refetch()} />

          {listQuery.isLoading ? (
            <TableSkeleton rows={5} />
          ) : (
            <ConsoleDataTable
              rows={listQuery.data?.items ?? []}
              getRowKey={(r, i) => readField(r, "id", "alert_id") + i}
              searchPlaceholder="Filter alerts by ID, severity, or deployment..."
              onSelectRow={setSelected}
              emptyTitle="No active or historical alerts"
              emptyDescription="No SLA or drift threshold alerts have been triggered."
              columns={[
                {
                  key: "id",
                  header: "Alert ID",
                  mono: true,
                  render: (r) => readField(r, "id", "alert_id"),
                },
                {
                  key: "severity",
                  header: "Severity",
                  render: (r) => <StatusBadge value={readField(r, "severity", "level")} />,
                },
                {
                  key: "type",
                  header: "Alert Type",
                  render: (r) => readField(r, "alert_type", "type", "message"),
                },
                {
                  key: "deployment",
                  header: "Deployment",
                  mono: true,
                  render: (r) => readField(r, "deployment_id"),
                },
                {
                  key: "created_at",
                  header: "Created",
                  mono: true,
                  render: (r) => formatTimestamp(r.created_at ?? r.createdAt),
                },
                {
                  key: "resolution",
                  header: "Resolution Status",
                  render: (r) => (
                    <StatusBadge value={readField(r, "resolution_status", "status")} />
                  ),
                },
              ]}
            />
          )}

          {selected && selectedId && selectedId !== "—" && (
            <div className="space-y-4 border border-solid border-white/22 bg-[#1a1a1a] p-5">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-solid border-white/14 pb-3">
                <h2 className="font-gemunu text-[21px] font-medium text-white">
                  Alert Detail · {selectedId}
                </h2>
                <div className="flex flex-wrap items-center gap-2">
                  {ackOp && permissions.canOperateLifecycle && (
                    <button
                      type="button"
                      onClick={() =>
                        setPendingAction({
                          op: ackOp,
                          title: `Acknowledge alert ${selectedId}`,
                          confirmLabel: "Acknowledge",
                        })
                      }
                      className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-white/25 px-3.5 font-geist text-[12.5px] font-medium text-white hover:border-white/60"
                    >
                      Acknowledge
                    </button>
                  )}
                  {resolveOp && permissions.canOperateLifecycle && (
                    <button
                      type="button"
                      onClick={() =>
                        setPendingAction({
                          op: resolveOp,
                          title: `Resolve alert ${selectedId}`,
                          confirmLabel: "Resolve Alert",
                        })
                      }
                      className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-[#d9d9d9] bg-[#d9d9d9] px-3.5 font-geist text-[12.5px] font-medium text-[#232323] hover:opacity-90"
                    >
                      Resolve
                    </button>
                  )}
                  <Link
                    to="/console/rollbacks"
                    className="inline-flex h-[40px] items-center gap-1.5 border border-solid border-cyan-400/50 bg-cyan-500/[0.1] px-3.5 font-geist text-[12.5px] font-medium text-cyan-100 hover:bg-cyan-500/[0.18]"
                  >
                    <span>Rollbacks</span>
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
              <ApiErrorBanner error={actionMutation.error} />
              <JsonViewer title="Alert Event Payload" value={selected} />
            </div>
          )}

          <ConfirmActionDialog
            open={Boolean(pendingAction)}
            title={pendingAction?.title ?? ""}
            description={`Submit ${pendingAction?.op.method} ${pendingAction?.op.path} to the Control Plane?`}
            confirmLabel={pendingAction?.confirmLabel}
            pending={actionMutation.isPending}
            onCancel={() => setPendingAction(null)}
            onConfirm={async () => {
              if (!pendingAction || !selectedId || selectedId === "—") return;
              try {
                await actionMutation.mutateAsync({
                  op: pendingAction.op,
                  pathParams: { alert_id: selectedId, id: selectedId },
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
