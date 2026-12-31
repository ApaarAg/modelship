import type { DiscoveredCapabilities, AuthSession } from "../types/console";
import type { RolePermissions } from "./rbac";

export type RouteProtectionDecision =
  | { action: "allow" }
  | { action: "loading" }
  | { action: "spec_unavailable" }
  | { action: "redirect_login" }
  | { action: "forbidden" };

export interface RouteProtectionInput {
  hasBaseUrl: boolean;
  isLoadingSpec: boolean;
  openApiError: Error | null;
  capabilities: Pick<DiscoveredCapabilities, "specLoaded" | "auth">;
  session: AuthSession | null;
  permissions: Pick<RolePermissions, "canManageAccess">;
  requireAdmin?: boolean;
}

/**
 * Evaluates whether a protected Console route should allow rendering, wait for
 * OpenAPI discovery, fail closed on unavailable discovery, redirect to sign-in,
 * or deny insufficient role permissions.
 */
export const evaluateRouteProtection = (
  input: RouteProtectionInput,
): RouteProtectionDecision => {
  if (!input.hasBaseUrl) {
    return { action: "allow" };
  }

  if (input.isLoadingSpec && !input.session) {
    return { action: "loading" };
  }

  // Fail closed: if the Control Plane URL is configured but OpenAPI discovery
  // failed or has not loaded yet, never silently bypass authentication.
  if (!input.session && (input.openApiError || !input.capabilities.specLoaded)) {
    return { action: "spec_unavailable" };
  }

  const authEnforced = Boolean(
    input.capabilities.auth.login ||
      input.capabilities.auth.me ||
      input.capabilities.auth.requiresAnyAuth,
  );

  if (authEnforced && !input.session) {
    return { action: "redirect_login" };
  }

  if (input.requireAdmin && input.session && !input.permissions.canManageAccess) {
    return { action: "forbidden" };
  }

  return { action: "allow" };
};

/**
 * Sanitizes post-login redirect paths so navigation stays strictly within /console.
 */
export const safeConsoleReturnPath = (raw: unknown): string => {
  if (typeof raw !== "string") return "/console";
  const trimmed = raw.trim();
  if (
    !trimmed ||
    trimmed.startsWith("//") ||
    trimmed.includes("\\") ||
    !/^\/console(?:\/|$|\?)/.test(trimmed)
  ) {
    return "/console";
  }
  return trimmed;
};
