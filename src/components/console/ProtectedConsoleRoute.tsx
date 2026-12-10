import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";

/**
 * Protects Console routes when connected to an authentication-enabled backend contract
 * (i.e. Control Plane URL is configured and OpenAPI exposes an auth login operation).
 * Unconfigured local preview remains accessible at /console and /console/settings so
 * developers can inspect connection status and configure their endpoint first.
 */
export const ProtectedConsoleRoute = ({
  children,
  requireAdmin = false,
}: {
  children: ReactNode;
  requireAdmin?: boolean;
}) => {
  const location = useLocation();
  const { config, capabilities, session, permissions, isLoadingSpec } = useConsoleEnvironment();

  const authEnforced = Boolean(config.baseUrl && capabilities.auth.login);

  if (config.baseUrl && isLoadingSpec && !session) {
    return (
      <div className="console-panel border border-solid border-white/16 p-6 font-geist text-[13.5px] text-white/70">
        Verifying backend OpenAPI authentication contract...
      </div>
    );
  }

  if (authEnforced && !session) {
    return <Navigate to="/console/login" state={{ from: location }} replace />;
  }

  if (requireAdmin && session && !permissions.canManageAccess) {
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
