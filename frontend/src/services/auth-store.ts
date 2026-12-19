import type { AuthLifecycleStatus, AuthSession, AuthUser } from "../types/console";
import { extractRoleStrings, hasExplicitRole, resolveHighestRole } from "../lib/rbac";

export interface AuthStateSnapshot {
  session: AuthSession | null;
  status: AuthLifecycleStatus;
  reason?: string;
}

type Listener = (snapshot: AuthStateSnapshot) => void;

const listeners = new Set<Listener>();

let authGeneration = 0;

/**
 * Sensitive access and refresh tokens remain strictly in JS memory.
 * They are never persisted to localStorage or sessionStorage and never logged.
 */
let currentState: AuthStateSnapshot = {
  session: null,
  status: "unauthenticated",
  reason: undefined,
};

const notify = () => {
  for (const fn of listeners) fn(currentState);
};

export const getAuthSnapshot = (): AuthStateSnapshot => currentState;

export const getAuthSession = (): AuthSession | null => currentState.session;

export const getAuthGeneration = (): number => authGeneration;

export const decodeJwtExpiryMs = (token: string | undefined): number | null => {
  if (!token || typeof token !== "string") return null;
  const parts = token.split(".");
  if (parts.length !== 3) return null;
  try {
    const base64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const padded = base64 + "=".repeat((4 - (base64.length % 4)) % 4);
    const json =
      typeof atob === "function"
        ? atob(padded)
        : Buffer.from(padded, "base64").toString("utf8");
    const parsed = JSON.parse(json) as { exp?: unknown };
    if (typeof parsed.exp === "number" && Number.isFinite(parsed.exp)) {
      return parsed.exp * 1000;
    }
    return null;
  } catch {
    return null;
  }
};

export const isSessionAccessExpired = (
  session: AuthSession | null,
  nowMs = Date.now(),
  skewMs = 5_000,
): boolean => {
  if (!session?.accessToken) return false;
  const expMs = session.expiresAt ?? decodeJwtExpiryMs(session.accessToken);
  if (expMs === null) return false;
  return nowMs + skewMs >= expMs;
};

export const redactSensitiveTokenText = (text: string): string =>
  text
    .replace(/((?:bearer|basic)\s+)[A-Za-z0-9\-._~+/]+=*/gi, "$1[REDACTED]")
    .replace(
      /("?(?:refresh_token|refreshToken|access_token|accessToken|id_token|idToken|api_key|apiKey|client_secret|clientSecret|secret|password|authorization|set-cookie|cookie)"?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;}]+)/gi,
      "$1[REDACTED]",
    )
    .replace(
      /([?&](?:X-Amz-Signature|X-Goog-Signature|sig|signature|token|access_token|api_key|key)=)[^&\s"'<>]+/gi,
      "$1[REDACTED]",
    )
    .replace(/\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b/g, "[REDACTED_JWT]");

export const setAuthSession = (
  session: AuthSession | null,
  opts?: { status?: AuthLifecycleStatus; reason?: string },
) => {
  authGeneration += 1;
  if (session) {
    const derivedExpiry =
      session.expiresAt ?? decodeJwtExpiryMs(session.accessToken) ?? undefined;
    currentState = {
      session: { ...session, expiresAt: derivedExpiry },
      status: "authenticated",
      reason: undefined,
    };
  } else {
    currentState = {
      session: null,
      status: opts?.status ?? "unauthenticated",
      reason: opts?.reason ? redactSensitiveTokenText(opts.reason) : undefined,
    };
  }
  notify();
};

/**
 * Updates the active session in place only if no login, logout, or backend switch
 * has occurred since expectedGeneration was captured.
 */
export const updateAuthSessionIfCurrent = (
  expectedGeneration: number,
  updater: (current: AuthSession) => AuthSession,
): boolean => {
  if (expectedGeneration !== authGeneration || !currentState.session) {
    return false;
  }
  const next = updater(currentState.session);
  const derivedExpiry =
    next.expiresAt ?? decodeJwtExpiryMs(next.accessToken) ?? undefined;
  currentState = {
    ...currentState,
    session: { ...next, expiresAt: derivedExpiry },
  };
  notify();
  return true;
};

export const markSessionTerminated = (
  status: Extract<AuthLifecycleStatus, "expired" | "revoked" | "unauthenticated">,
  reason?: string,
) => {
  setAuthSession(null, { status, reason });
};

export const subscribeAuthSession = (listener: Listener): (() => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

const getUserCandidate = (
  payload: Record<string, unknown> | null | undefined,
): Record<string, unknown> | null => {
  if (!payload || typeof payload !== "object") return null;
  return payload.user && typeof payload.user === "object" && !Array.isArray(payload.user)
    ? (payload.user as Record<string, unknown>)
    : payload;
};

export const payloadHasExplicitRole = (
  payload: Record<string, unknown> | null | undefined,
): boolean => {
  const candidate = getUserCandidate(payload);
  if (!candidate) return false;
  return (
    hasExplicitRole(candidate.role) ||
    hasExplicitRole(candidate.roles) ||
    hasExplicitRole(candidate.user_role)
  );
};

export const parseAuthUser = (
  payload: Record<string, unknown> | null | undefined,
): AuthUser | null => {
  const candidate = getUserCandidate(payload);
  if (!candidate) return null;

  const rawId = candidate.id ?? candidate.user_id ?? candidate.sub ?? candidate.email ?? candidate.username;
  if (!rawId) return null;

  const rawRoles = extractRoleStrings(candidate.role, candidate.roles, candidate.user_role);
  const role = resolveHighestRole(candidate.role, candidate.roles, candidate.user_role);

  return {
    id: String(rawId),
    email: typeof candidate.email === "string" ? candidate.email : undefined,
    username: typeof candidate.username === "string" ? candidate.username : undefined,
    name: typeof candidate.name === "string" ? candidate.name : undefined,
    role,
    roles: rawRoles.length > 0 ? rawRoles : undefined,
    permissions: Array.isArray(candidate.permissions)
      ? candidate.permissions.map(String)
      : undefined,
  };
};

/**
 * Merges a user object from a token refresh payload without silently downgrading
 * the existing user's role if the refresh payload omits role claims.
 */
export const mergeRefreshedAuthUser = (
  existing: AuthUser | null,
  payload: Record<string, unknown> | null | undefined,
): AuthUser | null => {
  const parsed = parseAuthUser(payload);
  if (!parsed) return existing;
  if (!existing) return parsed;
  if (!payloadHasExplicitRole(payload)) {
    return {
      ...existing,
      ...parsed,
      role: existing.role,
      roles: existing.roles,
      permissions: parsed.permissions ?? existing.permissions,
    };
  }
  return parsed;
};
