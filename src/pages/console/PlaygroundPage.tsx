/* eslint-disable */
import { useMemo, useState, type FormEvent } from "react";
import { Play } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import { formatTimestamp, readField, useBackendCollection } from "@/hooks/useBackendCollection";
import { ApiClientError, invokeOperation } from "@/services/api-client";
import {
  ApiErrorBanner,
  EmptyWorkspaceState,
  EndpointGapState,
  JsonViewer,
  PageHeader,
  StatusBadge,
} from "@/components/console/console-ui";
import type { GenericRecord } from "@/types/console";

export const PlaygroundPage = () => {
  const { config, capabilities, permissions, pushNotice } = useConsoleEnvironment();
  const deploymentsOp = capabilities.bindings.deployments.list;
  const predictOp =
    capabilities.bindings.deployments.actions.predict ??
    capabilities.bindings.predictions.actions.predict;
  const predictionsListOp = capabilities.bindings.predictions.list;

  const deploymentsQ = useBackendCollection("playground-deployments", deploymentsOp);
  const predictionsQ = useBackendCollection("playground-predictions", predictionsListOp);

  const deployments = deploymentsQ.data?.items ?? [];
  const [selectedDeploymentId, setSelectedDeploymentId] = useState<string>("");
  const [jsonInput, setJsonInput] = useState<string>("{\n  \n}");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<Error | null>(null);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<{
    data: unknown;
    status: number;
    latencyMs: number;
    requestId?: string;
    predictionId?: string;
  } | null>(null);

  const activeDeployment: GenericRecord | undefined = useMemo(() => {
    if (deployments.length === 0) return undefined;
    return (
      deployments.find((d) => readField(d, "id", "deployment_id") === selectedDeploymentId) ??
      deployments[0]
    );
  }, [deployments, selectedDeploymentId]);

  const activeId = activeDeployment
    ? readField(activeDeployment, "id", "deployment_id")
    : "";

  const isMultipart = predictOp?.requestBodyContentType === "multipart/form-data";

  const handleRunPrediction = async (e: FormEvent) => {
    e.preventDefault();
    if (!predictOp || !activeId) return;

    setValidationError(null);
    setApiError(null);

    let payload: unknown;
    if (isMultipart) {
      if (!selectedFile) {
        setValidationError("Select an input file matching the deployment's multipart schema.");
        return;
      }
      const fd = new FormData();
      fd.append("file", selectedFile);
      payload = fd;
    } else {
      try {
        payload = JSON.parse(jsonInput);
      } catch {
        setValidationError("Input payload must be valid JSON matching the API request schema.");
        return;
      }
    }

    setRunning(true);
    try {
      const res = await invokeOperation<Record<string, unknown>>(predictOp, {
        pathParams: { deployment_id: activeId, id: activeId },
        body: payload,
        refreshPath: capabilities.auth.refresh?.path,
      });
      const recId =
        typeof res.data === "object" && res.data
          ? readField(res.data, "prediction_id", "id")
          : undefined;
      setResult({
        data: res.data,
        status: res.status,
        latencyMs: res.latencyMs,
        requestId: res.requestId,
        predictionId: recId && recId !== "—" ? recId : undefined,
      });
      pushNotice({
        kind: "success",
        title: "Prediction executed",
        detail: `Deployment ${activeId} responded in ${res.latencyMs} ms`,
      });
      if (predictionsListOp) predictionsQ.refetch();
    } catch (err) {
      const errObj = err instanceof Error ? err : new ApiClientError("Prediction request failed", { status: 0 });
      setApiError(errObj);
      pushNotice({
        kind: "error",
        title: "Prediction failed",
        detail: errObj.message,
      });
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Model Playground"
        description="Test live deployed models against the Control Plane prediction contract. Supported input formats and schemas reflect the active deployment and OpenAPI definition."
      />

      {!capabilities.sections.playground.supported ? (
        <EndpointGapState
          featureName="Model Playground"
          reason={capabilities.sections.playground.reason}
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : deployments.length === 0 && !deploymentsQ.isLoading ? (
        <EmptyWorkspaceState
          title="No deployments available to test"
          description="Start at least one deployment before running interactive predictions in the Playground."
          cliHint="modelship deploy v2.4.0 --env staging"
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 desktop-sm:grid-cols-[290px_1fr_1fr]">
          {/* Left Panel: Deployment Selection & Input Contract */}
          <section className="console-panel space-y-4 border border-solid border-white/16 p-4">
            <div>
              <label
                htmlFor="playground-deployment-select"
                className="block font-geist text-[12px] font-medium text-white/60"
              >
                Active Deployment
              </label>
              <select
                id="playground-deployment-select"
                value={activeId}
                onChange={(e) => setSelectedDeploymentId(e.target.value)}
                className="mt-1.5 h-[40px] w-full border border-solid border-white/16 bg-[#141414] px-3 font-geist text-[13px] text-white focus-visible:outline-2 focus-visible:outline-white"
              >
                {deployments.map((d) => {
                  const id = readField(d, "id", "deployment_id");
                  return (
                    <option key={id} value={id}>
                      {readField(d, "name", "id", "deployment_id")} · {readField(d, "environment", "state")}
                    </option>
                  );
                })}
              </select>
            </div>

            {activeDeployment && (
              <dl className="divide-y divide-white/10 border-t border-solid border-white/12 pt-3 font-geist text-[12.5px]">
                <div className="flex justify-between gap-2 py-2">
                  <dt className="text-white/50">Model / Release</dt>
                  <dd className="truncate font-geist-mono text-white/90">
                    {readField(activeDeployment, "model_name", "release_version", "release_id", "name", "version")}
                  </dd>
                </div>
                <div className="flex justify-between gap-2 py-2">
                  <dt className="text-white/50">State</dt>
                  <dd>
                    <StatusBadge
                      value={readField(activeDeployment, "state", "status")}
                    />
                  </dd>
                </div>
                <div className="flex justify-between gap-2 py-2">
                  <dt className="text-white/50">Content Type</dt>
                  <dd className="font-geist-mono text-white/85">
                    {predictOp?.requestBodyContentType ?? "application/json"}
                  </dd>
                </div>
                <div className="py-2">
                  <dt className="text-white/50">Serving Endpoint</dt>
                  <dd className="mt-1 break-all font-geist-mono text-[11px] text-white/80">
                    {predictOp?.method} {predictOp?.path}
                  </dd>
                </div>
              </dl>
            )}

            {predictOp?.requestBodySchema && (
              <JsonViewer
                title="OpenAPI Input Contract"
                value={predictOp.requestBodySchema}
              />
            )}
          </section>

          {/* Main Panel: Input Form */}
          <section className="console-panel border border-solid border-white/16 p-4">
            <h2 className="font-gemunu text-[20px] font-medium text-white">Request Payload</h2>
            <form onSubmit={handleRunPrediction} className="mt-3 space-y-4">
              {isMultipart ? (
                <div className="space-y-2">
                  <label
                    htmlFor="playground-file-input"
                    className="block font-geist text-[12.5px] font-medium text-white/75"
                  >
                    Upload Input File (multipart/form-data)
                  </label>
                  <input
                    id="playground-file-input"
                    type="file"
                    onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
                    className="block w-full border border-solid border-white/16 bg-[#141414] p-2.5 font-geist text-[13px] text-white"
                  />
                </div>
              ) : (
                <div className="space-y-1.5">
                  <label
                    htmlFor="playground-json-input"
                    className="block font-geist text-[12.5px] font-medium text-white/75"
                  >
                    JSON Input
                  </label>
                  <textarea
                    id="playground-json-input"
                    value={jsonInput}
                    onChange={(e) => setJsonInput(e.target.value)}
                    rows={14}
                    className="w-full border border-solid border-white/16 bg-[#141414] p-3 font-geist-mono text-[12.5px] leading-[18px] text-white focus-visible:outline-2 focus-visible:outline-white"
                  />
                </div>
              )}

              {validationError && (
                <p role="alert" className="font-geist text-[12.5px] text-[#FCA5A5]">
                  {validationError}
                </p>
              )}

              <button
                type="submit"
                disabled={running || !activeId || (capabilities.auth.login && !permissions.canRunPredictions)}
                className="inline-flex h-[42px] cursor-pointer items-center gap-2 border border-solid border-[#d9d9d9] bg-[#d9d9d9] px-5 font-geist text-[13px] font-medium text-[#232323] hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-45"
              >
                <Play className="size-3.5" aria-hidden="true" />
                <span>{running ? "Running Prediction..." : "Run Prediction"}</span>
              </button>
            </form>
          </section>

          {/* Right Panel: Real Prediction Output */}
          <section className="console-panel space-y-4 border border-solid border-white/16 p-4">
            <h2 className="font-gemunu text-[20px] font-medium text-white">Prediction Result</h2>

            <ApiErrorBanner error={apiError} />

            {!result ? (
              <p className="font-geist text-[13px] leading-[20px] text-white/55">
                Submit a valid input payload to inspect the model response, measured round-trip
                latency, Request ID, and recorded Prediction ID.
              </p>
            ) : (
              <div className="space-y-3">
                <dl className="grid grid-cols-2 gap-2 border border-solid border-white/14 bg-[#141414] p-3 font-geist-mono text-[11.5px]">
                  <div>
                    <dt className="text-white/45">HTTP Status</dt>
                    <dd className="mt-0.5 text-white">{result.status}</dd>
                  </div>
                  <div>
                    <dt className="text-white/45">Measured Latency</dt>
                    <dd className="mt-0.5 tabular-nums text-white">{result.latencyMs} ms</dd>
                  </div>
                  {result.requestId && (
                    <div className="col-span-2">
                      <dt className="text-white/45">Request ID</dt>
                      <dd className="mt-0.5 break-all text-white">{result.requestId}</dd>
                    </div>
                  )}
                  {result.predictionId && (
                    <div className="col-span-2">
                      <dt className="text-white/45">Prediction ID</dt>
                      <dd className="mt-0.5 break-all text-white">{result.predictionId}</dd>
                    </div>
                  )}
                </dl>

                <JsonViewer title="Response Payload" value={result.data} />
              </div>
            )}

            {predictionsListOp && (
              <div className="border-t border-solid border-white/12 pt-4">
                <h3 className="font-geist text-[13px] font-medium text-white/80">
                  Recent Logged Predictions
                </h3>
                {(predictionsQ.data?.items ?? []).length === 0 ? (
                  <p className="mt-1.5 font-geist text-[12px] text-white/50">
                    No recorded predictions yet.
                  </p>
                ) : (
                  <ul className="mt-2 divide-y divide-white/10">
                    {(predictionsQ.data?.items ?? []).slice(0, 4).map((p, i) => (
                      <li key={i} className="flex items-center justify-between py-1.5 font-geist-mono text-[11px]">
                        <span className="truncate text-white/80">
                          {readField(p, "prediction_id", "id")}
                        </span>
                        <span className="text-white/45">
                          {formatTimestamp(p.created_at ?? p.timestamp)}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
};
