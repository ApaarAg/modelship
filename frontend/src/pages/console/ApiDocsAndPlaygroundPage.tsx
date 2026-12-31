/* eslint-disable */
import { useMemo, useState } from "react";
import { Play, Search } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import { apiRequest } from "@/services/api-client";
import { fillOperationPath } from "@/services/openapi-discovery";
import {
  ApiErrorBanner,
  ConfirmActionDialog,
  EndpointGapState,
  JsonViewer,
  PageHeader,
  StatusBadge,
} from "@/components/console/console-ui";
import type { OpenApiOperation } from "@/types/console";

export const ApiDocsPage = () => {
  const { config, capabilities, pushNotice } = useConsoleEnvironment();
  const [filter, setFilter] = useState("");
  const [selectedId, setSelectedId] = useState<string>("");
  const [paramValues, setParamValues] = useState<Record<string, string>>({});
  const [bodyInput, setBodyInput] = useState<string>("{\n  \n}");
  const [executing, setExecuting] = useState(false);
  const [execError, setExecError] = useState<Error | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [execResponse, setExecResponse] = useState<{
    status: number;
    latencyMs: number;
    headers: Record<string, string>;
    data: unknown;
  } | null>(null);

  const filteredOps = useMemo(() => {
    const q = filter.trim().toLowerCase();
    if (!q) return capabilities.operations;
    return capabilities.operations.filter(
      (op) =>
        op.path.toLowerCase().includes(q) ||
        op.method.toLowerCase().includes(q) ||
        (op.summary ?? "").toLowerCase().includes(q) ||
        op.tags.some((t) => t.toLowerCase().includes(q)),
    );
  }, [capabilities.operations, filter]);

  const activeOp: OpenApiOperation | undefined =
    filteredOps.find((o) => o.id === selectedId) ?? filteredOps[0];

  const isMutating =
    activeOp && ["POST", "PUT", "PATCH", "DELETE"].includes(activeOp.method);

  const executeOp = async () => {
    if (!activeOp) return;
    setExecuting(true);
    setExecError(null);
    try {
      const pathParams: Record<string, string> = {};
      const query: Record<string, string> = {};
      for (const p of activeOp.parameters) {
        const val = paramValues[p.name] ?? "";
        if (p.in === "path") pathParams[p.name] = val;
        if (p.in === "query" && val) query[p.name] = val;
      }
      const targetPath = fillOperationPath(activeOp.path, pathParams);

      let parsedBody: unknown;
      if (activeOp.method !== "GET" && activeOp.requestBodySchema && bodyInput.trim()) {
        parsedBody = JSON.parse(bodyInput);
      }

      const res = await apiRequest(targetPath, {
        method: activeOp.method,
        query,
        body: parsedBody,
        refreshPath: capabilities.auth.refresh?.path,
      });

      setExecResponse({
        status: res.status,
        latencyMs: res.latencyMs,
        headers: res.headers,
        data: res.data,
      });
      pushNotice({
        kind: "success",
        title: `${activeOp.method} ${targetPath}`,
        detail: `HTTP ${res.status} (${res.latencyMs} ms)`,
      });
    } catch (err) {
      const e = err instanceof Error ? err : new Error("Request execution failed.");
      setExecError(e);
    } finally {
      setExecuting(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="API Documentation & Explorer"
        description="Inspect and execute live operations generated strictly from the connected Control Plane /openapi.json specification. Sensitive credentials remain protected in memory."
      />

      {!capabilities.sections["api-docs"].supported ? (
        <EndpointGapState
          featureName="OpenAPI Specification"
          reason={capabilities.sections["api-docs"].reason}
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 desktop-sm:grid-cols-[320px_1fr]">
          {/* Operations List */}
          <aside className="console-panel flex max-h-[720px] flex-col border border-solid border-white/16">
            <div className="border-b border-solid border-white/14 p-3">
              <div className="relative">
                <Search
                  className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-white/40"
                  aria-hidden="true"
                />
                <input
                  type="search"
                  value={filter}
                  onChange={(e) => setFilter(e.target.value)}
                  placeholder="Filter operations..."
                  aria-label="Filter API operations"
                  className="h-[38px] w-full border border-solid border-white/16 bg-[#141414] pr-2.5 pl-8 font-geist text-[12.5px] text-white placeholder:text-white/40"
                />
              </div>
            </div>

            <ul className="flex-1 divide-y divide-white/10 overflow-y-auto">
              {filteredOps.map((op) => {
                const isSelected = op.id === activeOp?.id;
                return (
                  <li key={op.id}>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedId(op.id);
                        setParamValues({});
                        setBodyInput("{\n  \n}");
                        setExecError(null);
                        setExecResponse(null);
                      }}
                      className={`flex w-full cursor-pointer flex-col gap-1 px-3.5 py-2.5 text-left transition-colors ${
                        isSelected ? "bg-white/[0.08]" : "hover:bg-white/[0.03]"
                      }`}
                    >
                      <div className="flex items-center gap-2">
                        <span className="w-[52px] shrink-0 font-geist-mono text-[10.5px] font-semibold text-white/80">
                          {op.method}
                        </span>
                        <span className="truncate font-geist-mono text-[11.5px] text-white">
                          {op.path}
                        </span>
                      </div>
                      {op.summary && (
                        <span className="truncate font-geist text-[11.5px] text-white/50">
                          {op.summary}
                        </span>
                      )}
                    </button>
                  </li>
                );
              })}
            </ul>
          </aside>

          {/* Operation Details & Request Runner */}
          {activeOp && (
            <div className="console-panel space-y-4 border border-solid border-white/16 p-5">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-solid border-white/14 pb-3">
                <div>
                  <div className="flex items-center gap-2.5">
                    <StatusBadge value={activeOp.method} />
                    <h2 className="font-geist-mono text-[15px] font-medium text-white">
                      {activeOp.path}
                    </h2>
                  </div>
                  {(activeOp.summary || activeOp.description) && (
                    <p className="mt-1.5 font-geist text-[13px] text-white/65">
                      {activeOp.summary ?? activeOp.description}
                    </p>
                  )}
                </div>

                <button
                  type="button"
                  disabled={executing}
                  onClick={() => {
                    if (isMutating) {
                      setConfirmOpen(true);
                    } else {
                      executeOp();
                    }
                  }}
                  className="inline-flex h-[40px] cursor-pointer items-center gap-2 border border-solid border-[#d9d9d9] bg-[#d9d9d9] px-4 font-geist text-[13px] font-medium text-[#232323] hover:opacity-90 disabled:opacity-50"
                >
                  <Play className="size-3.5" aria-hidden="true" />
                  <span>{executing ? "Executing..." : "Execute Request"}</span>
                </button>
              </div>

              {activeOp.parameters.length > 0 && (
                <div className="space-y-2">
                  <h3 className="font-geist text-[12.5px] font-medium text-white/75">
                    Parameters
                  </h3>
                  <div className="grid grid-cols-1 gap-3 ipad:grid-cols-2">
                    {activeOp.parameters.map((p) => (
                      <div key={`${p.in}-${p.name}`} className="space-y-1">
                        <label className="block font-geist-mono text-[11px] text-white/65">
                          {p.name} ({p.in}){p.required ? " *" : ""}
                        </label>
                        <input
                          type="text"
                          value={paramValues[p.name] ?? ""}
                          onChange={(e) =>
                            setParamValues((prev) => ({ ...prev, [p.name]: e.target.value }))
                          }
                          placeholder={p.description ?? p.name}
                          className="h-[38px] w-full border border-solid border-white/16 bg-[#141414] px-2.5 font-geist-mono text-[12px] text-white"
                        />
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {activeOp.requestBodySchema && (
                <div className="grid grid-cols-1 gap-4 desktop-sm:grid-cols-2">
                  <JsonViewer title="Request Body Schema" value={activeOp.requestBodySchema} />
                  <div className="space-y-1.5">
                    <label className="block font-geist text-[12px] font-medium text-white/70">
                      Request Body JSON ({activeOp.requestBodyContentType ?? "application/json"})
                    </label>
                    <textarea
                      value={bodyInput}
                      onChange={(e) => setBodyInput(e.target.value)}
                      rows={10}
                      className="w-full border border-solid border-white/16 bg-[#141414] p-3 font-geist-mono text-[12px] text-white"
                    />
                  </div>
                </div>
              )}

              <ApiErrorBanner error={execError} />

              {execResponse && (
                <div className="space-y-3 border-t border-solid border-white/14 pt-4">
                  <div className="flex items-center gap-4 font-geist-mono text-[12px]">
                    <StatusBadge value={`HTTP ${execResponse.status}`} />
                    <span className="tabular-nums text-white/65">
                      {execResponse.latencyMs} ms
                    </span>
                  </div>
                  <JsonViewer title="Response Body" value={execResponse.data} />
                </div>
              )}
            </div>
          )}

          <ConfirmActionDialog
            open={confirmOpen}
            title="Confirm Mutating API Request"
            description={`You are about to send ${activeOp?.method} ${activeOp?.path} to the live Control Plane API. Proceed?`}
            confirmLabel="Send Request"
            destructive={activeOp?.method === "DELETE"}
            pending={executing}
            onCancel={() => setConfirmOpen(false)}
            onConfirm={async () => {
              setConfirmOpen(false);
              await executeOp();
            }}
          />
        </div>
      )}
    </div>
  );
};
