/* eslint-disable */
import { useEffect, useMemo, useState, type FormEvent } from "react";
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

  const deploymentsQ = useBackendCollection("deployments", deploymentsOp);
  const predictionsQ = useBackendCollection("predictions", predictionsListOp);

  const deployments = deploymentsQ.data?.items ?? [];
  const inferenceBaseUrl = config.inferenceBaseUrl;
  const playgroundSupported = Boolean(capabilities.sections.playground.supported || inferenceBaseUrl);

  const [selectedDeploymentId, setSelectedDeploymentId] = useState<string>("");
  const [jsonInput, setJsonInput] = useState<string>(
    '{\n  "inputs": {\n    "images_base64": []\n  }\n}',
  );
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [serveModelInfo, setServeModelInfo] = useState<Record<string, unknown> | null>(null);
  const [serveModelError, setServeModelError] = useState<string | null>(null);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<Error | null>(null);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<{
    data: unknown;
    status: number;
    latencyMs: number;
    requestId?: string;
    predictionId?: string;
    topPrediction?: string;
  } | null>(null);

  useEffect(() => {
    if (!inferenceBaseUrl) {
      setServeModelInfo(null);
      setServeModelError(null);
      return;
    }
    const controller = new AbortController();
    fetch(`${inferenceBaseUrl}/v1/model`, { signal: controller.signal })
      .then(async (r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return (await r.json()) as Record<string, unknown>;
      })
      .then((info) => {
        setServeModelInfo(info);
        setServeModelError(null);
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setServeModelInfo(null);
          setServeModelError(err instanceof Error ? err.message : "Unable to reach Inference API");
        }
      });
    return () => controller.abort();
  }, [inferenceBaseUrl]);

  const handleLoadSamplePng = () => {
    const canvas = document.createElement("canvas");
    canvas.width = 64;
    canvas.height = 64;
    const ctx = canvas.getContext("2d");
    if (ctx) {
      ctx.fillStyle = "#1d4ed8";
      ctx.fillRect(0, 0, 64, 64);
      ctx.fillStyle = "#22d3ee";
      ctx.fillRect(16, 16, 32, 32);
    }
    const dataUrl = canvas.toDataURL("image/png");
    const b64 = dataUrl.split(",")[1] ?? "";
    setJsonInput(JSON.stringify({ inputs: { images_base64: [b64] } }, null, 2));
    setValidationError(null);
  };

  const handleImageFileSelect = (file: File | null) => {
    setSelectedFile(file);
    if (!file || isMultipart) return;
    const reader = new FileReader();
    reader.onload = () => {
      const raw = String(reader.result ?? "");
      const b64 = raw.includes(",") ? raw.split(",")[1] : raw;
      setJsonInput(JSON.stringify({ inputs: { images_base64: [b64] } }, null, 2));
      setValidationError(null);
    };
    reader.readAsDataURL(file);
  };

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
    if (!predictOp && !inferenceBaseUrl) return;
    if (predictOp && !activeId) return;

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
      let resData: Record<string, unknown>;
      let resStatus: number;
      let resLatency: number;
      let resReqId: string | undefined;

      if (inferenceBaseUrl && !predictOp) {
        const t0 = performance.now();
        const resp = await fetch(`${inferenceBaseUrl}/v1/predict`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          signal: AbortSignal.timeout(10000),
        });
        resLatency = Math.round((performance.now() - t0) * 10) / 10;
        resStatus = resp.status;
        resReqId = resp.headers.get("x-request-id") ?? undefined;
        const parsed = (await resp.json().catch(() => ({}))) as Record<string, unknown>;
        if (!resp.ok) {
          throw new ApiClientError(
            String(parsed.message ?? `Inference API returned HTTP ${resp.status}`),
            { status: resp.status, requestId: resReqId },
          );
        }
        resData = parsed;
      } else {
        const res = await invokeOperation<Record<string, unknown>>(predictOp!, {
          pathParams: { deployment_id: activeId, id: activeId },
          body: payload,
          refreshPath: capabilities.auth.refresh?.path,
        });
        resData = res.data;
        resStatus = res.status;
        resLatency = res.latencyMs;
        resReqId = res.requestId;
      }

      const recId =
        typeof resData === "object" && resData
          ? readField(resData, "prediction_id", "id")
          : undefined;
      let topPrediction: string | undefined;
      const outputs = resData?.outputs as Record<string, unknown> | undefined;
      const labels = serveModelInfo?.class_labels as string[] | undefined;
      const logitsBatch = outputs?.logits as number[][] | undefined;
      if (Array.isArray(logitsBatch) && Array.isArray(logitsBatch[0]) && Array.isArray(labels)) {
        const row = logitsBatch[0];
        let maxIdx = 0;
        for (let i = 1; i < row.length; i += 1) {
          if (row[i] > row[maxIdx]) maxIdx = i;
        }
        if (labels[maxIdx]) topPrediction = labels[maxIdx];
      }

      setResult({
        data: resData,
        status: resStatus,
        latencyMs: resLatency,
        requestId: resReqId,
        predictionId: recId && recId !== "—" ? recId : undefined,
        topPrediction,
      });
      pushNotice({
        kind: "success",
        title: "Prediction executed",
        detail: `Inference responded in ${resLatency} ms`,
      });
      if (predictionsListOp) predictionsQ.refetch();
    } catch (err) {
      const errObj =
        err instanceof Error ? err : new ApiClientError("Prediction request failed", { status: 0 });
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

      {!playgroundSupported ? (
        <EndpointGapState
          featureName="Model Playground"
          reason={capabilities.sections.playground.reason}
          hasBaseUrl={Boolean(config.baseUrl)}
        />
      ) : deployments.length === 0 && !deploymentsQ.isLoading && !inferenceBaseUrl ? (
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
                    {predictOp
                      ? `${predictOp.method} ${predictOp.path}`
                      : `POST ${inferenceBaseUrl}/v1/predict`}
                  </dd>
                </div>
              </dl>
            )}

            {serveModelError && (
              <p role="alert" className="font-geist text-[12px] text-[#FCA5A5]">
                Serving /v1/model error: {serveModelError}
              </p>
            )}
            {(serveModelInfo || predictOp?.requestBodySchema) && (
              <JsonViewer
                title={serveModelInfo ? "Serving /v1/model Contract" : "OpenAPI Input Contract"}
                value={serveModelInfo ?? predictOp?.requestBodySchema}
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
                <div className="space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <label
                      htmlFor="playground-json-input"
                      className="block font-geist text-[12.5px] font-medium text-white/75"
                    >
                      JSON Input (PredictRequest)
                    </label>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={handleLoadSamplePng}
                        className="cursor-pointer border border-solid border-cyan-400/50 bg-cyan-500/[0.12] px-2.5 py-1 font-geist text-[11.5px] text-cyan-100 hover:bg-cyan-500/[0.2]"
                      >
                        Load Sample PNG
                      </button>
                      <label className="cursor-pointer border border-solid border-white/20 px-2.5 py-1 font-geist text-[11.5px] text-white/80 hover:border-white/50">
                        Upload Image
                        <input
                          type="file"
                          accept="image/*"
                          onChange={(e) => handleImageFileSelect(e.target.files?.[0] ?? null)}
                          className="sr-only"
                        />
                      </label>
                    </div>
                  </div>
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
                disabled={
                  running ||
                  (!inferenceBaseUrl && !activeId) ||
                  (Boolean(capabilities.auth.login) && !permissions.canRunPredictions)
                }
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
                  {result.topPrediction && (
                    <div className="col-span-2">
                      <dt className="text-white/45">Top Predicted Class</dt>
                      <dd className="mt-0.5 text-cyan-300">{result.topPrediction}</dd>
                    </div>
                  )}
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
