import type { ReactNode } from "react";
import { Link, Navigate, useLocation } from "react-router-dom";
import { KeyRound, RefreshCw, Settings, ShieldAlert } from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import { evaluateRouteProtection } from "@/lib/route-protection";

/**
 * Protects Console routes when connected to a Control Plane API.
 * Fails closed if OpenAPI discovery fails so authentication enforcement never
 * silently disappears. Unconfigured local preview remains accessible at
 * /console and /console/settings so developers can configure their endpoint first.
 */
export const ProtectedConsoleRoute = ({
  children,
  requireAdmin = false,
}: {
  children: ReactNode;
  requireAdmin?: boolean;
}) => {
  const location = useLocation();
  const {
    config,
    capabilities,
    session,
    permissions,
    isLoadingSpec,
    openApiError,
    refetchSpec,
  } = useConsoleEnvironment();

  const decision = evaluateRouteProtection({
    hasBaseUrl: Boolean(config.baseUrl),
    isLoadingSpec,
    openApiError,
    capabilities,
    session,
    permissions,
    requireAdmin,
  });

  if (decision.action === "loading") {
    return (
      <div className="console-panel border border-solid border-white/16 p-6 font-geist text-[13.5px] text-white/70">
        Verifying backend OpenAPI authentication contract...
      </div>
    );
  }

  if (decision.action === "spec_unavailable") {
    return (
      <div
        role="alert"
        className="console-panel border border-solid border-amber-500/40 p-6 font-geist text-[13.5px] text-white/80"
      >
        <div className="flex items-start gap-3">
          <ShieldAlert className="mt-0.5 size-5 shrink-0 text-amber-300" aria-hidden="true" />
          <div className="space-y-3">
            <div>
              <p className="font-gemunu text-[22px] font-medium text-white">
                Authentication Contract Unavailable
              </p>
              <p className="mt-1 text-white/65">
                Access to this route is paused because the backend OpenAPI specification could not be loaded to verify authentication requirements.
                {openApiError?.message ? ` (${openApiError.message})` : ""}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2.5">
              <button
                type="button"
                onClick={() => {
                  void refetchSpec();
                }}
                className="inline-flex h-[38px] cursor-pointer items-center gap-2 border border-solid border-cyan-400/55 bg-cyan-500/[0.12] px-3.5 text-[13px] font-medium text-cyan-100 hover:bg-cyan-500/[0.2]"
              >
                <RefreshCw className="size-3.5" aria-hidden="true" />
                <span>Retry Verification</span>
              </button>
              <Link
                to="/console/login"
                state={{ from: location }}
                className="inline-flex h-[38px] items-center gap-2 border border-solid border-white/20 px-3.5 text-[13px] font-medium text-white/80 hover:border-white/50"
              >
                <KeyRound className="size-3.5" aria-hidden="true" />
                <span>Sign In</span>
              </Link>
              <Link
                to="/console/settings"
                className="inline-flex h-[38px] items-center gap-2 border border-solid border-white/20 px-3.5 text-[13px] font-medium text-white/80 hover:border-white/50"
              >
                <Settings className="size-3.5" aria-hidden="true" />
                <span>API Settings</span>
              </Link>
            </div>
          </div>
        </div>
      </div>
    );
  }

  if (decision.action === "redirect_login") {
    return <Navigate to="/console/login" state={{ from: location }} replace />;
  }

  if (decision.action === "forbidden") {
    return (
      <div
        role="alert"
        className="console-panel border border-solid border-amber-500/40 p-6 font-geist text-[13.5px] text-white/80"
      >
        <p className="font-gemunu text-[22px] font-medium text-white">Insufficient Permissions</p>
        <p className="mt-1.5 text-white/65">
          Your authenticated backend role (<span className="font-geist-mono text-cyan-300">{permissions.role}</span>) does not include administration privileges for Team & Access. Final authorization is enforced by the Control Plane API.
        </p>
      </div>
    );
  }

  return <>{children}</>;
};
