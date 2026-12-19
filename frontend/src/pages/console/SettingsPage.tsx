/* eslint-disable */
import { useState, type FormEvent } from "react";
import { RefreshCw, RotateCcw } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import { SECTION_LABELS } from "@/services/openapi-discovery";
import { validateHttpBaseUrl } from "@/services/api-config";
import {
  ApiErrorBanner,
  PageHeader,
  StatusBadge,
  SuccessToastInline,
} from "@/components/console/console-ui";
import type { ConsoleSectionKey } from "@/types/console";

export const SettingsPage = () => {
  const {
    config,
    updateConfig,
    resetConfig,
    openApiError,
    isLoadingSpec,
    refetchSpec,
    capabilities,
    health,
    isCheckingHealth,
    refetchHealth,
  } = useConsoleEnvironment();

  const [baseUrlInput, setBaseUrlInput] = useState(config.baseUrl);
  const [inferenceUrlInput, setInferenceUrlInput] = useState(config.inferenceBaseUrl);
  const [openApiInput, setOpenApiInput] = useState(config.openApiPath);
  const [healthInput, setHealthInput] = useState(config.healthPath);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);
  const [urlError, setUrlError] = useState<string | null>(null);

  const handleSave = (e: FormEvent) => {
    e.preventDefault();
    const validation = validateHttpBaseUrl(baseUrlInput);
    if (!validation.valid) {
      setUrlError(validation.error ?? "Enter a valid http:// or https:// API Base URL.");
      setSavedNotice(null);
      return;
    }
    const infValidation = validateHttpBaseUrl(inferenceUrlInput);
    if (!infValidation.valid) {
      setUrlError(
        infValidation.error ?? "Enter a valid http:// or https:// Inference Serving URL.",
      );
      setSavedNotice(null);
      return;
    }
    setUrlError(null);
    const updated = {
      baseUrl: validation.normalized,
      inferenceBaseUrl: infValidation.normalized,
      openApiPath: openApiInput.trim() || "/openapi.json",
      healthPath: healthInput.trim() || "/health/ready",
    };
    updateConfig(updated);
    setBaseUrlInput(updated.baseUrl);
    setInferenceUrlInput(updated.inferenceBaseUrl);
    setSavedNotice(
      updated.baseUrl
        ? `Control Plane target updated to ${updated.baseUrl}. Probing /openapi.json and health endpoint.`
        : "Control Plane endpoint cleared.",
    );
  };

  const handleReset = () => {
    resetConfig();
    setBaseUrlInput("");
    setInferenceUrlInput("");
    setOpenApiInput("/openapi.json");
    setHealthInput("/health/ready");
    setUrlError(null);
    setSavedNotice("Cleared stored Control Plane settings and local session.");
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Settings"
        description="Configure the ModelShip Control Plane REST API endpoint used for OpenAPI discovery, health checks, authentication, and workspace operations."
        lastUpdated={health.checkedAt}
        actions={
          config.baseUrl ? (
            <button
              type="button"
              onClick={() => {
                refetchSpec();
                refetchHealth();
              }}
              className="inline-flex h-[40px] cursor-pointer items-center gap-2 border border-solid border-white/25 px-4 font-geist text-[13px] font-medium text-white hover:border-white/60 whitespace-nowrap"
            >
              <RefreshCw
                className={`size-4 ${isLoadingSpec || isCheckingHealth ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              <span>Re-probe API</span>
            </button>
          ) : undefined
        }
      />

      <SuccessToastInline message={savedNotice} />
      <ApiErrorBanner error={openApiError} onRetry={() => refetchSpec()} />

      <div className="grid grid-cols-1 gap-6 desktop-sm:grid-cols-[1.1fr_1fr]">
        <form
          onSubmit={handleSave}
          className="console-panel space-y-4 border border-solid border-white/16 p-5 ipad:p-6"
        >
          <h2 className="font-gemunu text-[22px] font-medium text-white">
            Control Plane Connection
          </h2>
          <p className="font-geist text-[13px] leading-[19px] text-white/60">
            Point the Console to your running ModelShip FastAPI / Control Plane REST server. All
            routes and schemas are introspected directly from its OpenAPI specification.
          </p>

          <div className="space-y-1.5">
            <label
              htmlFor="settings-base-url"
              className="block font-geist text-[12.5px] font-medium text-white/80"
            >
              Control Plane Base URL
            </label>
            <input
              id="settings-base-url"
              type="url"
              value={baseUrlInput}
              onChange={(e) => {
                setBaseUrlInput(e.target.value);
                if (urlError) setUrlError(null);
              }}
              placeholder="http://localhost:8000"
              aria-invalid={Boolean(urlError)}
              className="h-[42px] w-full border border-solid border-white/16 bg-[#141414] px-3 font-geist-mono text-[13px] text-white placeholder:text-white/35 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
            />
            {urlError && (
              <p role="alert" className="font-geist text-[12px] text-[#FCA5A5]">
                {urlError}
              </p>
            )}
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="settings-inference-url"
              className="block font-geist text-[12.5px] font-medium text-white/80"
            >
              Inference Serving Base URL (Optional Playground Target)
            </label>
            <input
              id="settings-inference-url"
              type="url"
              value={inferenceUrlInput}
              onChange={(e) => {
                setInferenceUrlInput(e.target.value);
                if (urlError) setUrlError(null);
              }}
              placeholder="http://127.0.0.1:8000"
              className="h-[42px] w-full border border-solid border-white/16 bg-[#141414] px-3 font-geist-mono text-[13px] text-white placeholder:text-white/35 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
            />
          </div>

          <div className="grid grid-cols-1 gap-4 ipad:grid-cols-2">
            <div className="space-y-1.5">
              <label
                htmlFor="settings-openapi-path"
                className="block font-geist text-[12.5px] font-medium text-white/80"
              >
                OpenAPI Spec Path
              </label>
              <input
                id="settings-openapi-path"
                type="text"
                value={openApiInput}
                onChange={(e) => setOpenApiInput(e.target.value)}
                placeholder="/openapi.json"
                className="h-[42px] w-full border border-solid border-white/16 bg-[#141414] px-3 font-geist-mono text-[13px] text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
              />
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="settings-health-path"
                className="block font-geist text-[12.5px] font-medium text-white/80"
              >
                Health Check Path (fallback)
              </label>
              <input
                id="settings-health-path"
                type="text"
                value={healthInput}
                onChange={(e) => setHealthInput(e.target.value)}
                placeholder="/health"
                className="h-[42px] w-full border border-solid border-white/16 bg-[#141414] px-3 font-geist-mono text-[13px] text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3 pt-2">
            <button
              type="submit"
              className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-[#d9d9d9] bg-[#d9d9d9] px-5 font-geist text-[13px] font-medium text-[#232323] hover:opacity-90 whitespace-nowrap"
            >
              Save & Connect
            </button>
            <button
              type="button"
              onClick={handleReset}
              className="inline-flex h-[40px] cursor-pointer items-center gap-2 border border-solid border-white/20 px-4 font-geist text-[13px] font-medium text-white/80 hover:border-white/50 whitespace-nowrap"
            >
              <RotateCcw className="size-3.5" aria-hidden="true" />
              <span>Disconnect</span>
            </button>
          </div>
        </form>

        <div className="console-panel space-y-4 border border-solid border-white/16 p-5 ipad:p-6">
          <h2 className="font-gemunu text-[22px] font-medium text-white">Live Probe Diagnostics</h2>
          <dl className="divide-y divide-white/10 font-geist text-[13px]">
            <div className="flex items-center justify-between gap-4 py-2.5">
              <dt className="text-white/55">Config Source</dt>
              <dd className="font-geist-mono text-white/90">{config.source}</dd>
            </div>
            <div className="flex items-center justify-between gap-4 py-2.5">
              <dt className="text-white/55">Active Base URL</dt>
              <dd className="truncate font-geist-mono text-white/90">
                {config.baseUrl || "Not set"}
              </dd>
            </div>
            <div className="flex items-center justify-between gap-4 py-2.5">
              <dt className="text-white/55">Health Status</dt>
              <dd>
                <StatusBadge value={health.status} />
              </dd>
            </div>
            <div className="flex items-center justify-between gap-4 py-2.5">
              <dt className="text-white/55">Health Probe Detail</dt>
              <dd className="truncate font-geist-mono text-[12px] text-white/75">{health.message}</dd>
            </div>
            <div className="flex items-center justify-between gap-4 py-2.5">
              <dt className="text-white/55">OpenAPI Specification</dt>
              <dd className="font-geist-mono text-[12px] text-white/90">
                {capabilities.specLoaded
                  ? `${capabilities.apiTitle ?? "API"} v${capabilities.apiVersion ?? "?"} (${capabilities.operations.length} ops)`
                  : "Not loaded"}
              </dd>
            </div>
          </dl>
        </div>
      </div>

      {/* Discovered Endpoint Support Matrix */}
      <div className="console-panel border border-solid border-white/16">
        <div className="border-b border-solid border-white/14 px-5 py-3.5">
          <h2 className="font-gemunu text-[20px] font-medium text-white">
            Discovered Workspace Capabilities
          </h2>
          <p className="mt-0.5 font-geist text-[12.5px] text-white/55">
            Automatically derived from the connected backend /openapi.json paths. Missing
            capabilities are marked unavailable until exposed by the Control Plane API.
          </p>
        </div>
        <div className="divide-y divide-white/10">
          {(Object.keys(capabilities.sections) as ConsoleSectionKey[]).map((key) => {
            const info = capabilities.sections[key];
            return (
              <div
                key={key}
                className="flex flex-col gap-2 px-5 py-3 ipad:flex-row ipad:items-center ipad:justify-between"
              >
                <div className="font-geist text-[13px] font-medium text-white">
                  {SECTION_LABELS[key]}
                </div>
                <div className="flex items-center gap-3">
                  {info.reason && (
                    <span className="font-geist text-[12px] text-white/50">{info.reason}</span>
                  )}
                  <StatusBadge value={info.supported ? "Supported" : "Unavailable"} />
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};
