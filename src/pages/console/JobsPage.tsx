import { useState } from "react";
import { RefreshCw, RotateCw, XCircle } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import { redactSensitiveTokenText } from "@/services/auth-store";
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

export const JobsPage = () => {
  const { config, capabilities, permissions } = useConsoleEnvironment();
  const listOp = capabilities.bindings.jobs.list;
  const detailOp = capabilities.bindings.jobs.detail;
  const retryOp = capabilities.bindings.jobs.actions.retry;
  const cancelOp =
    capabilities.bindings.jobs.actions.cancel ??
    capabilities.bindings.evaluations.actions.cancel;

  const listQuery = useBackendCollection("jobs", listOp);
  const actionMutation = useBackendAction(["jobs", "exports", "candidates"], ["job-detail"]);

  const [selected, setSelected] = useState<GenericRecord | null>(null);
  const [pendingAction, setPendingAction] = useState<{
    op: OpenApiOperation;
    title: string;
    description: string;
    confirmLabel: string;
    destructive?: boolean;
  } | null>(null);

  const selectedId = selected ? readField(selected, "job_id", "id", "task_id") : undefined;
  const detailQuery = useBackendDetail(
    "job-detail",
    detailOp,
    selectedId && selectedId !== "—"
      ? { job_id: selectedId, id: selectedId }
      : undefined,
  );
  const activeDetail = detailQuery.data?.data ?? selected;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Jobs"
        description="Monitor asynchronous Control Plane jobs including candidate evaluations, ONNX exports, and retries. Inspect failure details and execution history."
        lastUpdated={listQuery.data?.fetchedAt}
        actions={
          listOp ? (
            <button
              type="button"
              onClick={() => {
                void listQuery.refetch();
              }}
              className="inline-flex h-[40px] cursor-pointer items-center gap-2 border border-solid border-white/25 px-4 font-geist text-[13px] font-medium text-white hover:border-cyan-400/60 whitespace-nowrap"
            >
              <RefreshCw className={`size-3.5 ${listQuery.isFetching ? "animate-spin" : ""}`} aria-hidden="true" />
              <span>Refresh</span>
            </button>
          ) : undefined
        }
      />

      {!capabilities.sections.jobs.supported ? (
        <EndpointGapState
          featureName="Background Jobs"
          reason={capabilities.sections.jobs.reason}
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <>
          <ApiErrorBanner
            error={listQuery.error ?? detailQuery.error ?? actionMutation.error}
            onRetry={() => {
              if (listQuery.error) void listQuery.refetch();
              if (detailQuery.error) void detailQuery.refetch();
            }}
          />

          {!listOp ? (
            <div className="console-panel border border-solid border-white/16 p-5 font-geist text-[13px] text-white/70">
              No job listing endpoint (GET /jobs) was exposed in the connected OpenAPI spec. Single-job status lookups use{" "}
              <span className="font-geist-mono text-cyan-300">
                {detailOp?.method} {detailOp?.path}
              </span>.
            </div>
          ) : listQuery.isLoading ? (
            <TableSkeleton rows={5} />
          ) : (
            <ConsoleDataTable
              rows={listQuery.data?.items ?? []}
              getRowKey={(r, i) => readField(r, "job_id", "id", "task_id") + i}
              searchPlaceholder="Filter jobs by ID, type, status, or error..."
              onSelectRow={setSelected}
              emptyTitle="No background jobs recorded"
              emptyDescription="Async evaluation, export, and deployment tasks reported by the Control Plane appear here."
              columns={[
                {
                  key: "id",
                  header: "Job ID",
                  mono: true,
                  render: (r) => readField(r, "job_id", "id", "task_id"),
                },
                {
                  key: "type",
                  header: "Job Type",
                  mono: true,
                  render: (r) => readField(r, "job_type", "type", "task_name", "kind"),
                },
                {
                  key: "status",
                  header: "Status",
                  render: (r) => <StatusBadge value={readField(r, "status", "state")} />,
                },
                {
                  key: "attempts",
                  header: "Attempts",
                  align: "right",
                  mono: true,
                  render: (r) => readField(r, "attempts", "retry_count", "attempt"),
                },
                {
                  key: "error",
                  header: "Failure Summary",
                  render: (r) => {
                    const msg = readField(r, "error", "error_message", "failure_reason");
                    return msg === "—" ? "—" : redactSensitiveTokenText(msg).slice(0, 64);
                  },
                },
                {
                  key: "updated_at",
                  header: "Updated",
                  mono: true,
                  render: (r) => formatTimestamp(r.updated_at ?? r.finished_at ?? r.created_at),
                },
              ]}
            />
          )}

          {activeDetail && selectedId && selectedId !== "—" && (
            <div className="console-panel space-y-4 border border-solid border-white/22 p-5">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-solid border-white/14 pb-3">
                <h2 className="font-gemunu text-[21px] font-medium text-white">
                  Job Detail · {selectedId}
                </h2>
                <div className="flex flex-wrap items-center gap-2">
                  {retryOp && permissions.canOperateLifecycle && (
                    <button
                      type="button"
                      onClick={() =>
                        setPendingAction({
                          op: retryOp,
                          title: `Retry job ${selectedId}`,
                          description: `Dispatch ${retryOp.method} ${retryOp.path} to retry this job?`,
                          confirmLabel: "Retry Job",
                        })
                      }
                      className="inline-flex h-[40px] cursor-pointer items-center gap-1.5 border border-solid border-cyan-400/55 bg-cyan-500/[0.12] px-3.5 font-geist text-[12.5px] font-medium text-cyan-100 hover:bg-cyan-500/[0.2]"
                    >
                      <RotateCw className="size-3.5" aria-hidden="true" />
                      <span>Retry</span>
                    </button>
                  )}
                  {cancelOp && permissions.canOperateLifecycle && (
                    <button
                      type="button"
                      onClick={() =>
                        setPendingAction({
                          op: cancelOp,
                          title: `Cancel job ${selectedId}`,
                          description: `Cancel running job ${selectedId} via ${cancelOp.method} ${cancelOp.path}?`,
                          confirmLabel: "Cancel Job",
                          destructive: true,
                        })
                      }
                      className="inline-flex h-[40px] cursor-pointer items-center gap-1.5 border border-solid border-[#DC2626]/55 bg-[#DC2626]/14 px-3.5 font-geist text-[12.5px] font-medium text-[#FCA5A5] hover:bg-[#DC2626]/24"
                    >
                      <XCircle className="size-3.5" aria-hidden="true" />
                      <span>Cancel</span>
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
              <JsonViewer title="Execution History & Failure Envelope" value={activeDetail} />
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
                  pathParams: { job_id: selectedId, id: selectedId },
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
