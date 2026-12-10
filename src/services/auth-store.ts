import type { AuthLifecycleStatus, AuthSession, AuthUser } from "../types/console";
import { normalizeRole } from "../lib/rbac";

export interface AuthStateSnapshot {
  session: AuthSession | null;
  status: AuthLifecycleStatus;
  reason?: string;
}

type Listener = (snapshot: AuthStateSnapshot) => void;

const listeners = new Set<Listener>();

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
    .replace(/(bearer\s+)[A-Za-z0-9\-._~+/]+=*/gi, "$1[REDACTED]")
    .replace(/("?(?:refresh_token|refreshToken|access_token|accessToken|password)"?\s*[:=]\s*)"?[^"\s,}]+/gi, "$1[REDACTED]");

export const setAuthSession = (
  session: AuthSession | null,
  opts?: { status?: AuthLifecycleStatus; reason?: string },
) => {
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

export const parseAuthUser = (
  payload: Record<string, unknown> | null | undefined,
): AuthUser | null => {
  if (!payload || typeof payload !== "object") return null;
  const candidate =
    payload.user && typeof payload.user === "object"
      ? (payload.user as Record<string, unknown>)
      : payload;

  const rawId = candidate.id ?? candidate.user_id ?? candidate.sub ?? candidate.email ?? candidate.username;
  if (!rawId) return null;

  const role = normalizeRole(candidate.role ?? candidate.roles ?? candidate.user_role);

  return {
    id: String(rawId),
    email: typeof candidate.email === "string" ? candidate.email : undefined,
    username: typeof candidate.username === "string" ? candidate.username : undefined,
    name: typeof candidate.name === "string" ? candidate.name : undefined,
    role,
    permissions: Array.isArray(candidate.permissions)
      ? candidate.permissions.map(String)
      : undefined,
  };
};
