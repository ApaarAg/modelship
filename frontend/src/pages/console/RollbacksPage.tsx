import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight, RotateCcw } from "lucide-react";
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

export const RollbacksPage = () => {
  const { config, capabilities, permissions } = useConsoleEnvironment();
  const listOp = capabilities.bindings.rollbacks.list;
  const authorizeOp =
    capabilities.bindings.rollbacks.actions.authorize ??
    capabilities.bindings.rollbacks.actions.approve;
  const executeOp =
    capabilities.bindings.rollbacks.actions.execute ??
    capabilities.bindings.rollbacks.actions.rollback ??
    capabilities.bindings.deployments.actions.rollback ??
    capabilities.bindings.releases.actions.rollback;

  const listQuery = useBackendCollection("rollbacks", listOp);
  const actionMutation = useBackendAction(
    ["rollbacks", "deployments", "releases"],
    ["deployment-detail", "release-detail"],
  );

  const [selected, setSelected] = useState<GenericRecord | null>(null);
  const [executeOpen, setExecuteOpen] = useState(false);
  const [pathParamValues, setPathParamValues] = useState<Record<string, string>>({});
  const [executeBody, setExecuteBody] = useState('{\n  "target_release_id": "",\n  "reason": ""\n}');
  const [parseError, setParseError] = useState<string | null>(null);
  const [pendingAction, setPendingAction] = useState<{
    op: OpenApiOperation;
    title: string;
    description: string;
    confirmLabel: string;
    destructive?: boolean;
  } | null>(null);

  const selectedId = selected ? readField(selected, "id", "rollback_id") : undefined;
  const executePlaceholders = useMemo(() => {
    if (!executeOp) return [];
    const names = Array.from(executeOp.path.matchAll(/\{([^}]+)\}/g)).map((m) => m[1]);
    return Array.from(new Set(names));
  }, [executeOp]);

  useEffect(() => {
    if (!executeOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !actionMutation.isPending) setExecuteOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [executeOpen, actionMutation.isPending]);

  const handleSubmitRollback = async () => {
    if (!executeOp) return;
    setParseError(null);
    let body: unknown;
    try {
      body = executeBody.trim() ? JSON.parse(executeBody) : undefined;
    } catch {
      setParseError("Rollback payload must be valid JSON matching the OpenAPI schema.");
      return;
    }
    const pathParams: Record<string, string> = {};
    for (const name of executePlaceholders) {
      const val = (pathParamValues[name] ?? "").trim();
      if (!val) {
        setParseError(`Enter a value for required path parameter "${name}".`);
        return;
      }
      pathParams[name] = val;
    }

    try {
      await actionMutation.mutateAsync({
        op: executeOp,
        pathParams: Object.keys(pathParams).length > 0 ? pathParams : undefined,
        body,
        actionLabel: "Execute rollback",
      });
      setExecuteOpen(false);
      setPathParamValues({});
    } catch {
      // Error surfaced via actionMutation.error banner inside the modal
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Rollbacks"
        description="Review rollback history, authorize rollback requests, and revert live deployments to previously signed immutable releases. Authorization is enforced server-side."
        lastUpdated={listQuery.data?.fetchedAt}
        actions={
          <>
            <Link
              to="/console/alerts"
              className="inline-flex h-[40px] items-center gap-1.5 border border-solid border-white/25 px-3.5 font-geist text-[13px] font-medium text-white hover:border-cyan-400/60 whitespace-nowrap"
            >
              <span>Alerts</span>
              <ArrowUpRight className="size-3.5" aria-hidden="true" />
            </Link>
            {executeOp && permissions.canApproveReleases && (
              <button
                type="button"
                onClick={() => setExecuteOpen(true)}
                className="inline-flex h-[40px] cursor-pointer items-center gap-2 border border-solid border-[#DC2626]/65 bg-[#DC2626]/18 px-4 font-geist text-[13px] font-medium text-[#FECACA] hover:bg-[#DC2626]/28 whitespace-nowrap"
              >
                <RotateCcw className="size-3.5" aria-hidden="true" />
                <span>Execute Rollback</span>
              </button>
            )}
          </>
        }
      />

      {!capabilities.sections.rollbacks.supported ? (
        <EndpointGapState
          featureName="Rollbacks"
          reason={capabilities.sections.rollbacks.reason}
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <>
          <ApiErrorBanner error={listQuery.error ?? actionMutation.error} onRetry={() => listQuery.refetch()} />

          {!listOp ? (
            <div className="console-panel border border-solid border-white/16 p-5 font-geist text-[13px] text-white/70">
              No standalone rollback history endpoint (GET /rollbacks) was exposed in the connected OpenAPI spec. Rollback execution uses{" "}
              <span className="font-geist-mono text-cyan-300">
                {executeOp?.method} {executeOp?.path}
              </span>.
            </div>
          ) : listQuery.isLoading ? (
            <TableSkeleton rows={5} />
          ) : (
            <ConsoleDataTable
              rows={listQuery.data?.items ?? []}
              getRowKey={(r, i) => readField(r, "rollback_id", "id") + i}
              searchPlaceholder="Filter rollbacks by ID, deployment, release, or status..."
              onSelectRow={setSelected}
              emptyTitle="No rollback events recorded"
              emptyDescription="Rollback authorizations and executions returned by the Control Plane appear here."
              columns={[
                {
                  key: "id",
                  header: "Rollback ID",
                  mono: true,
                  render: (r) => readField(r, "rollback_id", "id"),
                },
                {
                  key: "deployment",
                  header: "Deployment",
                  mono: true,
                  render: (r) => readField(r, "deployment_id"),
                },
                {
                  key: "target",
                  header: "Target Release",
                  mono: true,
                  render: (r) => readField(r, "target_release_id", "release_id", "target_version"),
                },
                {
                  key: "status",
                  header: "Status",
                  render: (r) => <StatusBadge value={readField(r, "status", "state")} />,
                },
                {
                  key: "reason",
                  header: "Reason",
                  render: (r) => readField(r, "reason", "trigger", "alert_id"),
                },
                {
                  key: "created_at",
                  header: "Timestamp",
                  mono: true,
                  render: (r) => formatTimestamp(r.created_at ?? r.executed_at ?? r.timestamp),
                },
              ]}
            />
          )}

          {selected && selectedId && selectedId !== "—" && (
            <div className="console-panel space-y-4 border border-solid border-white/22 p-5">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-solid border-white/14 pb-3">
                <h2 className="font-gemunu text-[21px] font-medium text-white">
                  Rollback Record · {selectedId}
                </h2>
                <div className="flex flex-wrap items-center gap-2">
                  {authorizeOp && permissions.canApproveReleases && (
                    <button
                      type="button"
                      onClick={() =>
                        setPendingAction({
                          op: authorizeOp,
                          title: `Authorize rollback ${selectedId}`,
                          description: `Authorize rollback ${selectedId} via ${authorizeOp.method} ${authorizeOp.path}?`,
                          confirmLabel: "Authorize",
                        })
                      }
                      className="inline-flex h-[40px] cursor-pointer items-center border border-solid border-cyan-400/55 bg-cyan-500/[0.12] px-3.5 font-geist text-[12.5px] font-medium text-cyan-100 hover:bg-cyan-500/[0.2]"
                    >
                      Authorize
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
              <JsonViewer title="Rollback Envelope" value={selected} />
            </div>
          )}

          {executeOpen && executeOp && (
            <div
              role="dialog"
              aria-modal="true"
              aria-label="Execute rollback"
              onClick={(e) => {
                if (e.target === e.currentTarget && !actionMutation.isPending) setExecuteOpen(false);
              }}
              className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
            >
              <div className="w-full max-w-[500px] space-y-4 border border-solid border-[#DC2626]/50 bg-[#1c1c1c] p-6">
                <h2 className="font-gemunu text-[22px] font-medium text-white">Execute Rollback</h2>
                <p className="font-geist text-[12.5px] text-white/65">
                  Reverts traffic via{" "}
                  <span className="font-geist-mono text-cyan-300">
                    {executeOp.method} {executeOp.path}
                  </span>. Only Approver and Admin roles can execute rollbacks.
                </p>
                {executePlaceholders.map((paramName) => (
                  <div key={paramName} className="space-y-1.5">
                    <label
                      htmlFor={`rollback-param-${paramName}`}
                      className="block font-geist text-[12.5px] text-white/80"
                    >
                      Path parameter: <span className="font-geist-mono text-cyan-300">{`{${paramName}}`}</span>
                    </label>
                    <input
                      id={`rollback-param-${paramName}`}
                      type="text"
                      value={pathParamValues[paramName] ?? ""}
                      onChange={(e) =>
                        setPathParamValues((prev) => ({ ...prev, [paramName]: e.target.value }))
                      }
                      placeholder={paramName}
                      className="h-[40px] w-full border border-solid border-white/16 bg-[#141414] px-3 font-geist-mono text-[12.5px] text-white"
                    />
                  </div>
                ))}
                <div className="space-y-1.5">
                  <label htmlFor="rollback-json-body" className="block font-geist text-[12.5px] text-white/80">
                    Rollback Request Payload (JSON)
                  </label>
                  <textarea
                    id="rollback-json-body"
                    rows={6}
                    value={executeBody}
                    onChange={(e) => setExecuteBody(e.target.value)}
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
                    onClick={() => setExecuteOpen(false)}
                    className="inline-flex h-[40px] cursor-pointer items-center border border-solid border-white/20 px-4 font-geist text-[13px] text-white/80"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    disabled={actionMutation.isPending}
                    onClick={() => {
                      void handleSubmitRollback();
                    }}
                    className="inline-flex h-[40px] cursor-pointer items-center border border-solid border-[#DC2626]/70 bg-[#DC2626] px-4 font-geist text-[13px] font-medium text-white disabled:opacity-50"
                  >
                    {actionMutation.isPending ? "Executing..." : "Confirm Rollback"}
                  </button>
                </div>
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
                  pathParams: { rollback_id: selectedId, id: selectedId },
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
