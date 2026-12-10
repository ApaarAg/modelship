import { Link } from "react-router-dom";
import { ArrowLeft, Layers, Settings } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import { PageHeader, StatusBadge } from "@/components/console/console-ui";
import type { ConsoleSectionKey, OpenApiOperation } from "@/types/console";

interface ModuleSpec {
  group: string;
  title: string;
  description: string;
  plannedScope: string[];
  matchHints: string[];
}

const MODULE_SPECS: Record<Exclude<ConsoleSectionKey, "overview" | "settings">, ModuleSpec> = {
  experiments: {
    group: "Workspace",
    title: "Experiments",
    description:
      "Track training runs, hyperparameters, artifact lineages, and metric comparisons across ModelShip projects.",
    plannedScope: [
      "Run telemetry explorer and hyperparameter diff",
      "Baseline comparison and artifact digest inspection",
      "Candidate promotion handoff from verified runs",
    ],
    matchHints: ["/experiment", "/run"],
  },
  models: {
    group: "Workspace",
    title: "Models",
    description:
      "Browse registered model families, version histories, schemas, and attached release artifacts.",
    plannedScope: [
      "Registered model catalog and version metadata",
      "Tensor signature and ONNX compatibility ledger",
      "Upstream experiment & release cross-references",
    ],
    matchHints: ["/model"],
  },
  candidates: {
    group: "Workspace",
    title: "Candidates",
    description:
      "Review candidate checkpoints queued for quality gates, regression evaluations, and SHA-256 verification.",
    plannedScope: [
      "Candidate manifest and checksum inspection",
      "Quality gate evaluation verdicts",
      "Release creation handoff",
    ],
    matchHints: ["/candidate", "/verify", "/gate"],
  },
  releases: {
    group: "Release Management",
    title: "Releases",
    description:
      "Inspect immutable signed releases, cryptographic receipts, and promotion readiness.",
    plannedScope: [
      "Signed release receipts and SHA-256 verification",
      "Release lifecycle state transitions",
      "Approver authorization workflows",
    ],
    matchHints: ["/release", "/promot"],
  },
  deployments: {
    group: "Release Management",
    title: "Deployments",
    description:
      "Operate serving targets across staging, shadow, and production environments.",
    plannedScope: [
      "Deployment package inventory and rollout states",
      "Serving endpoint lifecycle controls",
      "Environment promotion and health checks",
    ],
    matchHints: ["/deploy", "/environment"],
  },
  rollbacks: {
    group: "Release Management",
    title: "Rollbacks",
    description:
      "Audit rollback events and revert live traffic back to previously signed immutable releases.",
    plannedScope: [
      "Rollback trigger history and incident linkage",
      "Target release diffing before revert",
      "Controlled execution with server-enforced RBAC",
    ],
    matchHints: ["/rollback"],
  },
  predictions: {
    group: "Operations",
    title: "Predictions",
    description:
      "Audit prediction request records, payloads, latencies, and model version attribution.",
    plannedScope: [
      "Searchable prediction audit ledger",
      "Request/response trace metadata",
      "Latency and error breakdown per deployment",
    ],
    matchHints: ["/predict", "/infer"],
  },
  monitoring: {
    group: "Operations",
    title: "Monitoring",
    description:
      "Analyze latency distributions, throughput trends, performance evaluations, and feature drift.",
    plannedScope: [
      "Time-series latency & error rate charts",
      "Feature and output drift reports",
      "Deployment SLA health thresholds",
    ],
    matchHints: ["/monitor", "/metric", "/drift", "/performance"],
  },
  alerts: {
    group: "Operations",
    title: "Alerts",
    description:
      "Triage drift breaches, serving latency violations, and automated policy alerts.",
    plannedScope: [
      "Active incident triage queue",
      "Alert acknowledgement and resolution actions",
      "Direct rollback jump-links",
    ],
    matchHints: ["/alert"],
  },
  playground: {
    group: "Developer Tools",
    title: "Playground",
    description:
      "Execute live test predictions against active deployments using contract-derived request schemas.",
    plannedScope: [
      "Deployment-bound request builder",
      "Schema-validated JSON and multipart payloads",
      "Live response latency and prediction ID inspector",
    ],
    matchHints: ["/predict", "/infer", "/deploy"],
  },
  "api-docs": {
    group: "Developer Tools",
    title: "API Reference",
    description:
      "Interactive Control Plane REST OpenAPI 3.x browser derived directly from the connected backend.",
    plannedScope: [
      "Endpoint & schema explorer from /openapi.json",
      "Request parameter & body templates",
      "Authenticated test invocation",
    ],
    matchHints: ["/"],
  },
  access: {
    group: "Administration",
    title: "Team & Access",
    description:
      "Inspect authenticated identity, server-issued roles, and RBAC directory policies.",
    plannedScope: [
      "Server-verified profile & permission claims",
      "Team member roles and access directory",
      "Session & token audit controls",
    ],
    matchHints: ["/user", "/auth", "/role"],
  },
};

export const Phase2PlaceholderPage = ({
  sectionKey,
}: {
  sectionKey: Exclude<ConsoleSectionKey, "overview" | "settings">;
}) => {
  const { config, capabilities, permissions, session } = useConsoleEnvironment();
  const spec = MODULE_SPECS[sectionKey];
  const sectionSupport = capabilities.sections[sectionKey];

  const matchingOps: OpenApiOperation[] =
    sectionKey === "api-docs"
      ? capabilities.operations.slice(0, 12)
      : capabilities.operations.filter((op) =>
          spec.matchHints.some((hint) => op.path.toLowerCase().includes(hint)),
        );

  return (
    <div className="space-y-6">
      <PageHeader
        title={spec.title}
        description={spec.description}
        actions={
          <>
            <Link
              to="/console"
              className="inline-flex h-[40px] items-center gap-2 border border-solid border-white/25 px-4 font-geist text-[13px] font-medium text-white hover:border-white/55 whitespace-nowrap"
            >
              <ArrowLeft className="size-3.5" aria-hidden="true" />
              <span>Workspace Overview</span>
            </Link>
            <Link
              to="/console/settings"
              className="inline-flex h-[40px] items-center gap-2 border border-solid border-cyan-400/50 bg-cyan-500/[0.1] px-4 font-geist text-[13px] font-medium text-cyan-200 hover:bg-cyan-500/[0.18] whitespace-nowrap"
            >
              <Settings className="size-3.5" aria-hidden="true" />
              <span>API Settings</span>
            </Link>
          </>
        }
      />

      <div className="grid grid-cols-1 gap-4 desktop-sm:grid-cols-2">
        <section className="console-panel border border-solid border-white/16 p-6">
          <div className="flex items-center justify-between gap-3">
            <span className="font-geist-mono text-[11px] tracking-[0.06em] uppercase text-cyan-300">
              {spec.group} · Phase 1 Route Shell
            </span>
            <StatusBadge value={sectionSupport?.supported ? "Contract Ready" : "Phase 2 Placeholder"} />
          </div>
          <h2 className="mt-3 font-gemunu text-[22px] font-medium text-white">
            Planned Module Scope
          </h2>
          <p className="mt-1.5 font-geist text-[13px] leading-[20px] text-white/60">
            This navigation destination is scaffolded as part of Console Foundation (Phase 1). Full workflows for {spec.title} ship in Phase 2.
          </p>
          <ul className="mt-4 space-y-2 border-t border-solid border-white/12 pt-4">
            {spec.plannedScope.map((item) => (
              <li key={item} className="flex items-start gap-2.5 font-geist text-[13px] text-white/80">
                <Layers className="mt-0.5 size-3.5 shrink-0 text-cyan-400/80" aria-hidden="true" />
                <span>{item}</span>
              </li>
            ))}
          </ul>
          {session && (
            <p className="mt-4 border-t border-solid border-white/12 pt-3 font-geist text-[12px] text-white/55">
              Active backend role: <span className="font-geist-mono text-white/85">{permissions.role}</span> (authoritative checks enforced server-side).
            </p>
          )}
        </section>

        <section className="console-panel border border-solid border-white/16 p-6">
          <div className="flex items-center justify-between gap-3">
            <span className="font-geist-mono text-[11px] tracking-[0.06em] uppercase text-white/50">
              Backend Contract Inspection
            </span>
            <StatusBadge value={config.baseUrl ? (capabilities.specLoaded ? "OpenAPI Loaded" : "Awaiting Spec") : "Not Connected"} />
          </div>
          <h2 className="mt-3 font-gemunu text-[22px] font-medium text-white">
            Discovered Endpoints
          </h2>

          {!config.baseUrl ? (
            <p className="mt-2 font-geist text-[13px] leading-[20px] text-white/60">
              No Control Plane API URL configured yet. Configure your API endpoint in Settings to inspect available paths in <code className="font-geist-mono text-white/85">/openapi.json</code>.
            </p>
          ) : !capabilities.specLoaded ? (
            <p className="mt-2 font-geist text-[13px] leading-[20px] text-white/60">
              Waiting for a valid OpenAPI 3.x document from <span className="font-geist-mono text-white/85">{config.baseUrl}{config.openApiPath}</span>.
            </p>
          ) : matchingOps.length === 0 ? (
            <p className="mt-2 font-geist text-[13px] leading-[20px] text-white/60">
              {sectionSupport?.reason ?? "No matching paths discovered for this module in the connected OpenAPI specification."}
            </p>
          ) : (
            <ul className="mt-3 divide-y divide-white/10">
              {matchingOps.slice(0, 8).map((op) => (
                <li key={op.id} className="flex items-center justify-between gap-3 py-2 text-[12.5px]">
                  <div className="flex min-w-0 items-center gap-2.5">
                    <span className="w-[48px] shrink-0 font-geist-mono text-[11px] font-semibold text-cyan-300">
                      {op.method}
                    </span>
                    <span className="truncate font-geist-mono text-white/90">{op.path}</span>
                  </div>
                  {op.requiresAuth && (
                    <span className="shrink-0 font-geist-mono text-[10px] text-white/45">Auth</span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
};
