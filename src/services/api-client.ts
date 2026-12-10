import { loadApiConfig } from "./api-config";
import {
  getAuthSession,
  isSessionAccessExpired,
  markSessionTerminated,
  parseAuthUser,
  redactSensitiveTokenText,
  setAuthSession,
} from "./auth-store";
import type { HealthProbeResult, OpenApiDocument, OpenApiOperation } from "../types/console";
import { fillOperationPath } from "./openapi-discovery";

export class ApiClientError extends Error {
  status: number;
  code?: string;
  detail?: unknown;
  requestId?: string;
  latencyMs?: number;

  constructor(
    message: string,
    opts: { status: number; code?: string; detail?: unknown; requestId?: string; latencyMs?: number },
  ) {
    super(redactSensitiveTokenText(message));
    this.name = "ApiClientError";
    this.status = opts.status;
    this.code = opts.code;
    this.detail = opts.detail;
    this.requestId = opts.requestId;
    this.latencyMs = opts.latencyMs;
  }
}

export interface RequestOptions {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  query?: Record<string, string | number | boolean | undefined | null>;
  signal?: AbortSignal;
  skipAuth?: boolean;
  skipRefresh?: boolean;
  refreshPath?: string;
}

export interface ApiResponseEnvelope<T = unknown> {
  data: T;
  status: number;
  latencyMs: number;
  requestId?: string;
  headers: Record<string, string>;
}

let inFlightRefresh: Promise<string | null> | null = null;

const buildUrl = (
  baseUrl: string,
  path: string,
  query?: Record<string, string | number | boolean | undefined | null>,
): string => {
  const cleanPath = path.startsWith("/") ? path : `/${path}`;
  const full = `${baseUrl}${cleanPath}`;
  if (!query) return full;
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v !== undefined && v !== null && String(v) !== "") {
      params.set(k, String(v));
    }
  }
  const qs = params.toString();
  return qs ? `${full}?${qs}` : full;
};

const extractErrorMessage = (payload: unknown, fallbackStatus: number): string => {
  if (!payload || typeof payload !== "object") {
    return fallbackStatus ? `Request failed with HTTP ${fallbackStatus}` : "Network error reaching API";
  }
  const p = payload as Record<string, unknown>;
  if (typeof p.detail === "string") return redactSensitiveTokenText(p.detail);
  if (Array.isArray(p.detail) && p.detail[0] && typeof p.detail[0] === "object") {
    const first = p.detail[0] as Record<string, unknown>;
    if (typeof first.msg === "string") return redactSensitiveTokenText(first.msg);
  }
  if (typeof p.message === "string") return redactSensitiveTokenText(p.message);
  if (typeof p.error === "string") return redactSensitiveTokenText(p.error);
  return `Request failed with HTTP ${fallbackStatus}`;
};

const isRevokedDetail = (payload: unknown): boolean => {
  const text = typeof payload === "string" ? payload : JSON.stringify(payload ?? "");
  return /revok|reuse|blacklisted|invalidated/i.test(text);
};

export const attemptRefreshToken = async (
  baseUrl: string,
  refreshPath: string,
): Promise<string | null> => {
  const session = getAuthSession();
  if (!session) return null;

  if (!session.refreshToken && !session.cookieMode) {
    markSessionTerminated("expired", "Your session expired. Sign in again to continue.");
    return null;
  }

  if (inFlightRefresh) return inFlightRefresh;

  inFlightRefresh = (async () => {
    try {
      const res = await fetch(buildUrl(baseUrl, refreshPath), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: session.cookieMode ? "include" : "same-origin",
        body: session.refreshToken
          ? JSON.stringify({ refresh_token: session.refreshToken })
          : undefined,
      });

      if (!res.ok) {
        let payload: unknown = null;
        try {
          payload = await res.json();
        } catch {
          payload = null;
        }
        const status = isRevokedDetail(payload) ? "revoked" : "expired";
        markSessionTerminated(
          status,
          status === "revoked"
            ? "Session refresh token was revoked. Please sign in again."
            : "Your session has expired. Please sign in again.",
        );
        return null;
      }

      const data = (await res.json()) as Record<string, unknown>;
      const nextAccess =
        (typeof data.access_token === "string" && data.access_token) ||
        (typeof data.accessToken === "string" && data.accessToken) ||
        (typeof data.token === "string" && data.token) ||
        "";

      if (!nextAccess && !session.cookieMode) {
        markSessionTerminated("expired", "Refresh response omitted access token.");
        return null;
      }

      const nextRefresh =
        (typeof data.refresh_token === "string" && data.refresh_token) ||
        (typeof data.refreshToken === "string" && data.refreshToken) ||
        session.refreshToken;

      const expiresIn =
        typeof data.expires_in === "number"
          ? Date.now() + data.expires_in * 1000
          : undefined;

      setAuthSession({
        ...session,
        accessToken: nextAccess || session.accessToken,
        refreshToken: nextRefresh,
        expiresAt: expiresIn,
        user: parseAuthUser(data) ?? session.user,
      });
      return nextAccess || "__cookie__";
    } catch {
      markSessionTerminated("expired", "Unable to refresh session. Please sign in again.");
      return null;
    } finally {
      inFlightRefresh = null;
    }
  })();

  return inFlightRefresh;
};

export async function apiRequest<T = unknown>(
  path: string,
  options: RequestOptions = {},
): Promise<ApiResponseEnvelope<T>> {
  const config = loadApiConfig();
  if (!config.baseUrl) {
    throw new ApiClientError("Control Plane API URL is not configured.", { status: 0, code: "UNCONFIGURED" });
  }

  // Proactive access token rotation when token exp has passed and refresh endpoint exists
  const initialSession = getAuthSession();
  if (
    !options.skipAuth &&
    !options.skipRefresh &&
    options.refreshPath &&
    initialSession &&
    isSessionAccessExpired(initialSession)
  ) {
    await attemptRefreshToken(config.baseUrl, options.refreshPath);
  }

  const startedAt = performance.now();
  const method = (options.method ?? "GET").toUpperCase();
  const url = buildUrl(config.baseUrl, path, options.query);
  const headers: Record<string, string> = { ...(options.headers ?? {}) };

  const session = getAuthSession();
  if (!options.skipAuth && session?.accessToken && !session.cookieMode) {
    headers.Authorization = `${session.tokenType ?? "Bearer"} ${session.accessToken}`;
  }

  let fetchBody: BodyInit | undefined;
  if (options.body !== undefined) {
    if (options.body instanceof FormData || typeof options.body === "string") {
      fetchBody = options.body;
    } else {
      headers["Content-Type"] = headers["Content-Type"] ?? "application/json";
      fetchBody = JSON.stringify(options.body);
    }
  }

  let response: Response;
  try {
    response = await fetch(url, {
      method,
      headers,
      body: fetchBody,
      credentials: session?.cookieMode ? "include" : "same-origin",
      signal: options.signal,
    });
  } catch (err) {
    const latencyMs = Math.round(performance.now() - startedAt);
    if ((err as Error)?.name === "AbortError") {
      throw err;
    }
    throw new ApiClientError(
      `Unable to reach ${config.baseUrl}${path}. Check that the Control Plane API is running and CORS allows this origin.`,
      { status: 0, code: "NETWORK_ERROR", latencyMs },
    );
  }

  if (response.status === 401 && !options.skipAuth && !options.skipRefresh) {
    if (options.refreshPath && session) {
      const refreshed = await attemptRefreshToken(config.baseUrl, options.refreshPath);
      if (refreshed) {
        return apiRequest<T>(path, { ...options, skipRefresh: true });
      }
    } else if (session) {
      markSessionTerminated("expired", "Your session expired. Sign in again to continue.");
    }
  }

  const latencyMs = Math.round(performance.now() - startedAt);
  const requestId = response.headers.get("x-request-id") ?? undefined;
  const responseHeaders: Record<string, string> = {};
  response.headers.forEach((val, key) => {
    responseHeaders[key] = val;
  });

  const text = await response.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = text;
    }
  }

  if (!response.ok) {
    throw new ApiClientError(extractErrorMessage(parsed, response.status), {
      status: response.status,
      detail: parsed,
      requestId,
      latencyMs,
    });
  }

  return {
    data: parsed as T,
    status: response.status,
    latencyMs,
    requestId,
    headers: responseHeaders,
  };
}

export const fetchOpenApiSpec = async (signal?: AbortSignal): Promise<OpenApiDocument> => {
  const config = loadApiConfig();
  if (!config.baseUrl) {
    throw new ApiClientError("Control Plane API URL is not configured.", { status: 0, code: "UNCONFIGURED" });
  }
  const { data } = await apiRequest<OpenApiDocument>(config.openApiPath, {
    method: "GET",
    signal,
    skipAuth: true,
    skipRefresh: true,
  });
  if (!data || typeof data !== "object" || !data.paths) {
    throw new ApiClientError(
      `Endpoint ${config.openApiPath} did not return a valid OpenAPI 3.x document.`,
      { status: 502, code: "INVALID_OPENAPI" },
    );
  }
  return data;
};

export const probeApiHealth = async (
  healthPathOverride?: string,
  signal?: AbortSignal,
): Promise<HealthProbeResult> => {
  const config = loadApiConfig();
  const checkedAt = new Date().toISOString();
  if (!config.baseUrl) {
    return {
      status: "unconfigured",
      checkedAt,
      message: "No Control Plane API URL configured.",
    };
  }

  const targetPath = healthPathOverride ?? config.healthPath;
  try {
    const res = await apiRequest<Record<string, unknown>>(targetPath, {
      method: "GET",
      signal,
      skipRefresh: true,
    });
    return {
      status: "connected",
      httpStatus: res.status,
      latencyMs: res.latencyMs,
      checkedAt,
      message: `HTTP ${res.status} (${res.latencyMs} ms)`,
      payload: typeof res.data === "object" && res.data ? res.data : undefined,
    };
  } catch (err) {
    if (err instanceof ApiClientError) {
      if (err.status >= 500 || (err.status > 0 && err.status !== 404)) {
        return {
          status: "degraded",
          httpStatus: err.status,
          latencyMs: err.latencyMs,
          checkedAt,
          message: `HTTP ${err.status}: ${err.message}`,
        };
      }
      return {
        status: "unreachable",
        httpStatus: err.status || undefined,
        latencyMs: err.latencyMs,
        checkedAt,
        message: err.message,
      };
    }
    return {
      status: "unreachable",
      checkedAt,
      message: (err as Error)?.message ?? "Health probe aborted.",
    };
  }
};

export const invokeOperation = async <T = unknown>(
  op: OpenApiOperation,
  opts: {
    pathParams?: Record<string, string | number>;
    query?: Record<string, string | number | boolean | undefined | null>;
    body?: unknown;
    signal?: AbortSignal;
    refreshPath?: string;
  } = {},
): Promise<ApiResponseEnvelope<T>> => {
  const resolvedPath = opts.pathParams ? fillOperationPath(op.path, opts.pathParams) : op.path;
  return apiRequest<T>(resolvedPath, {
    method: op.method,
    query: opts.query,
    body: opts.body,
    signal: opts.signal,
    refreshPath: opts.refreshPath,
  });
};

export const normalizeCollectionPayload = <T extends Record<string, unknown>>(payload: unknown): {
  items: T[];
  total: number;
} => {
  if (Array.isArray(payload)) {
    return { items: payload as T[], total: payload.length };
  }
  if (payload && typeof payload === "object") {
    const obj = payload as Record<string, unknown>;
    const listCandidate =
      obj.items ?? obj.data ?? obj.results ?? obj.records ?? obj.experiments ?? obj.runs ?? obj.models ?? obj.candidates ?? obj.releases ?? obj.deployments ?? obj.rollbacks ?? obj.environments ?? obj.predictions ?? obj.alerts ?? obj.users;
    if (Array.isArray(listCandidate)) {
      const totalVal =
        typeof obj.total === "number"
          ? obj.total
          : typeof obj.count === "number"
            ? obj.count
            : listCandidate.length;
      return { items: listCandidate as T[], total: totalVal };
    }
  }
  return { items: [], total: 0 };
};
