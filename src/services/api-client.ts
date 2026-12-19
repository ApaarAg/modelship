import { loadApiConfig } from "./api-config";
import {
  getAuthGeneration,
  getAuthSession,
  getAuthSnapshot,
  isSessionAccessExpired,
  markSessionTerminated,
  mergeRefreshedAuthUser,
  redactSensitiveTokenText,
  updateAuthSessionIfCurrent,
} from "./auth-store";
import type {
  HealthProbeResult,
  OpenApiDocument,
  OpenApiOperation,
} from "../types/console";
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
  credentials?: RequestCredentials;
}

export interface ApiResponseEnvelope<T = unknown> {
  data: T;
  status: number;
  latencyMs: number;
  requestId?: string;
  headers: Record<string, string>;
}

let inFlightRefresh: {
  promise: Promise<string | null>;
  generation: number;
  baseUrl: string;
} | null = null;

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
  if (typeof payload === "string" && payload.trim()) {
    // Avoid dumping full HTML documents into error banners
    if (/^\s*<!doctype|^\s*<html/i.test(payload)) {
      return fallbackStatus ? `Request failed with HTTP ${fallbackStatus}` : "Unexpected HTML response from API";
    }
    return redactSensitiveTokenText(payload.trim().slice(0, 320));
  }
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

const buildSessionTerminatedError = (fallbackStatus = 401, latencyMs?: number): ApiClientError => {
  const snap = getAuthSnapshot();
  const isRevoked = snap.status === "revoked";
  return new ApiClientError(
    snap.reason ??
      (isRevoked
        ? "Session refresh token was revoked. Please sign in again."
        : "Your session has expired. Please sign in again."),
    {
      status: fallbackStatus,
      code: isRevoked ? "SESSION_REVOKED" : "SESSION_EXPIRED",
      latencyMs,
    },
  );
};

export const isSameOriginUrl = (targetUrl: string, baseUrl: string): boolean => {
  if (!baseUrl) return false;
  try {
    const base = new URL(baseUrl);
    const target = new URL(targetUrl, base.href);
    return (
      (target.protocol === "http:" || target.protocol === "https:") &&
      target.origin === base.origin
    );
  } catch {
    return false;
  }
};

export const sanitizeDownloadFilename = (raw: string): string => {
  const stripped = raw
    .replace(/[\x00-\x1f\x7f]/g, "")
    .split(/[\\/]/)
    .filter((seg) => seg && seg !== "." && seg !== "..")
    .pop();
  return stripped ? stripped.slice(0, 200) : "artifact";
};

export interface BuiltLoginRequest {
  body: Record<string, string> | string | FormData;
  headers: Record<string, string>;
  credentials: RequestCredentials;
}

const pickSchemaBranchForLogin = (
  schema: Record<string, unknown> | undefined,
  identifier: string,
): Record<string, unknown> | undefined => {
  if (!schema) return undefined;
  if (schema.properties && typeof schema.properties === "object" && !Array.isArray(schema.properties)) {
    return schema;
  }
  const branches = Array.isArray(schema.oneOf)
    ? schema.oneOf
    : Array.isArray(schema.anyOf)
      ? schema.anyOf
      : undefined;
  if (!branches) return schema;

  const objectBranches = branches.filter(
    (b): b is Record<string, unknown> =>
      Boolean(b && typeof b === "object" && !Array.isArray(b) && (b as Record<string, unknown>).properties),
  );
  if (objectBranches.length === 0) return schema;

  const looksLikeEmail = identifier.includes("@");
  const preferred = objectBranches.find((b) => {
    const props = b.properties as Record<string, unknown>;
    return looksLikeEmail ? "email" in props : "username" in props;
  });
  return preferred ?? objectBranches[0];
};

/**
 * Constructs a login request payload strictly aligned to the discovered OpenAPI
 * requestBody content type and schema instead of sending duplicate guessed fields.
 */
export const buildLoginRequest = (
  loginOp: Pick<OpenApiOperation, "requestBodyContentType" | "requestBodySchema">,
  identifier: string,
  password: string,
  opts?: { usesCookies?: boolean; baseUrl?: string; currentOrigin?: string },
): BuiltLoginRequest => {
  const contentType = loginOp.requestBodyContentType ?? "application/json";
  const schema = pickSchemaBranchForLogin(loginOp.requestBodySchema, identifier);
  const props =
    schema?.properties && typeof schema.properties === "object" && !Array.isArray(schema.properties)
      ? (schema.properties as Record<string, Record<string, unknown>>)
      : undefined;
  const required = Array.isArray(schema?.required)
    ? new Set(schema.required.filter((k): k is string => typeof k === "string"))
    : new Set<string>();

  const fields: Record<string, string> = {};

  if (props && Object.keys(props).length > 0) {
    const hasEmail = "email" in props;
    const hasUsername = "username" in props;
    const hasIdentifier = "identifier" in props;
    const hasLogin = "login" in props;

    let idKey: string | undefined;
    if (hasEmail && !hasUsername) {
      idKey = "email";
    } else if (hasUsername && !hasEmail) {
      idKey = "username";
    } else if (hasEmail && hasUsername) {
      if (required.has("email") && !required.has("username")) idKey = "email";
      else if (required.has("username") && !required.has("email")) idKey = "username";
      else idKey = identifier.includes("@") ? "email" : "username";
    } else if (hasIdentifier) {
      idKey = "identifier";
    } else if (hasLogin) {
      idKey = "login";
    }

    const passwordKey = "password" in props ? "password" : undefined;

    if (!idKey || !passwordKey) {
      throw new Error(
        `Login request schema does not declare recognized identifier/password fields (found: ${Object.keys(props).join(", ")}).`,
      );
    }

    fields[idKey] = identifier;
    fields[passwordKey] = password;

    if (
      contentType === "application/x-www-form-urlencoded" &&
      "grant_type" in props &&
      required.has("grant_type")
    ) {
      const gt = props.grant_type;
      if (gt?.const === "password" || gt?.default === "password") {
        fields.grant_type = "password";
      }
    }
  } else if (contentType === "application/x-www-form-urlencoded") {
    fields.username = identifier;
    fields.password = password;
  } else {
    // When OpenAPI omits a login requestBody schema, send a single identifier key
    // instead of guessing both email and username simultaneously.
    const idKey = identifier.includes("@") ? "email" : "username";
    fields[idKey] = identifier;
    fields.password = password;
  }

  let sameOrigin = false;
  if (opts?.baseUrl && opts?.currentOrigin) {
    sameOrigin = isSameOriginUrl(opts.baseUrl, opts.currentOrigin);
  } else if (opts?.baseUrl && typeof window !== "undefined" && window.location?.origin) {
    sameOrigin = isSameOriginUrl(opts.baseUrl, window.location.origin);
  }
  const credentials: RequestCredentials =
    opts?.usesCookies || sameOrigin ? "include" : "same-origin";

  if (contentType === "application/x-www-form-urlencoded") {
    return {
      body: new URLSearchParams(fields).toString(),
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      credentials,
    };
  }

  if (contentType === "multipart/form-data") {
    const formData = new FormData();
    for (const [k, v] of Object.entries(fields)) {
      formData.append(k, v);
    }
    return {
      body: formData,
      headers: {},
      credentials,
    };
  }

  return {
    body: fields,
    headers: {},
    credentials,
  };
};

export const attemptRefreshToken = async (
  baseUrl: string,
  refreshPath: string,
): Promise<string | null> => {
  const session = getAuthSession();
  if (!session) return null;

  const expectedGeneration = getAuthGeneration();

  if (!session.refreshToken && !session.cookieMode) {
    if (getAuthGeneration() === expectedGeneration) {
      markSessionTerminated("expired", "Your session expired. Sign in again to continue.");
    }
    return null;
  }

  if (
    inFlightRefresh &&
    inFlightRefresh.generation === expectedGeneration &&
    inFlightRefresh.baseUrl === baseUrl
  ) {
    return inFlightRefresh.promise;
  }

  const entryRef: { current: typeof inFlightRefresh } = { current: null };
  const refreshPromise = (async () => {
      try {
        const hasBody = Boolean(session.refreshToken);
        const res = await fetch(buildUrl(baseUrl, refreshPath), {
          method: "POST",
          headers: hasBody ? { "Content-Type": "application/json" } : undefined,
          credentials: session.cookieMode ? "include" : "same-origin",
          body: hasBody ? JSON.stringify({ refresh_token: session.refreshToken }) : undefined,
        });

        // If user logged out, logged in again, or switched backends while refresh was in flight,
        // discard this stale refresh response completely.
        if (getAuthGeneration() !== expectedGeneration) {
          return null;
        }

        if (!res.ok) {
          let payload: unknown = null;
          try {
            payload = await res.json();
          } catch {
            payload = null;
          }
          if (getAuthGeneration() !== expectedGeneration) {
            return null;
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

        const text = await res.text();
        if (getAuthGeneration() !== expectedGeneration) {
          return null;
        }

        let data: Record<string, unknown> = {};
        if (text) {
          try {
            const parsed = JSON.parse(text);
            if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
              data = parsed as Record<string, unknown>;
            }
          } catch {
            if (!session.cookieMode) {
              markSessionTerminated("expired", "Refresh response was not valid JSON.");
              return null;
            }
          }
        }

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

        const updated = updateAuthSessionIfCurrent(expectedGeneration, (latest) => ({
          ...latest,
          accessToken: nextAccess || latest.accessToken,
          refreshToken: nextRefresh,
          expiresAt: expiresIn,
          user: mergeRefreshedAuthUser(latest.user, data),
        }));
        if (!updated) return null;
        return nextAccess || "__cookie__";
      } catch {
        if (getAuthGeneration() === expectedGeneration) {
          markSessionTerminated("expired", "Unable to refresh session. Please sign in again.");
        }
        return null;
      } finally {
        if (entryRef.current && inFlightRefresh === entryRef.current) {
          inFlightRefresh = null;
        }
      }
    })();

  entryRef.current = {
    generation: expectedGeneration,
    baseUrl,
    promise: refreshPromise,
  };
  inFlightRefresh = entryRef.current;
  return refreshPromise;
};

export async function apiRequest<T = unknown>(
  path: string,
  options: RequestOptions = {},
): Promise<ApiResponseEnvelope<T>> {
  const config = loadApiConfig();
  if (!config.baseUrl) {
    throw new ApiClientError("Control Plane API URL is not configured.", { status: 0, code: "UNCONFIGURED" });
  }

  // Proactive access token rotation when token exp has passed and refresh endpoint exists.
  // If proactive refresh fails, abort immediately instead of issuing an unauthenticated call.
  const initialSession = getAuthSession();
  if (
    !options.skipAuth &&
    !options.skipRefresh &&
    options.refreshPath &&
    initialSession &&
    isSessionAccessExpired(initialSession)
  ) {
    const refreshed = await attemptRefreshToken(config.baseUrl, options.refreshPath);
    if (!refreshed) {
      throw buildSessionTerminatedError(401, 0);
    }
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

  const credentials: RequestCredentials =
    options.credentials ??
    (options.skipAuth ? "omit" : session?.cookieMode ? "include" : "same-origin");

  let response: Response;
  try {
    response = await fetch(url, {
      method,
      headers,
      body: fetchBody,
      credentials,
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

  if (response.status === 401 && !options.skipAuth) {
    if (!options.skipRefresh && options.refreshPath && session) {
      const refreshed = await attemptRefreshToken(config.baseUrl, options.refreshPath);
      if (refreshed) {
        return apiRequest<T>(path, { ...options, skipRefresh: true });
      }
      throw buildSessionTerminatedError(401, Math.round(performance.now() - startedAt));
    }
    if (session) {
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

export const fetchArtifactBlob = async (opts: {
  op?: OpenApiOperation;
  artifactId: string;
  extraParams?: Record<string, string | number>;
  directUrl?: string;
  refreshPath?: string;
  signal?: AbortSignal;
}): Promise<Blob> => {
  const config = loadApiConfig();

  let targetUrl = opts.directUrl;
  if (!targetUrl && opts.op) {
    if (!config.baseUrl) {
      throw new ApiClientError("Control Plane API URL is not configured.", {
        status: 0,
        code: "UNCONFIGURED",
      });
    }
    const resolved = fillOperationPath(opts.op.path, {
      artifact_id: opts.artifactId,
      id: opts.artifactId,
      ...(opts.extraParams ?? {}),
    });
    targetUrl = buildUrl(config.baseUrl, resolved);
  }

  if (!targetUrl) {
    throw new ApiClientError("No backend artifact download endpoint exposed in /openapi.json.", {
      status: 0,
      code: "MISSING_ENDPOINT",
    });
  }

  let parsedTarget: URL;
  try {
    parsedTarget = config.baseUrl
      ? new URL(targetUrl, `${config.baseUrl}/`)
      : new URL(targetUrl);
  } catch {
    throw new ApiClientError("Invalid artifact download URL.", {
      status: 0,
      code: "INVALID_URL",
    });
  }

  if (parsedTarget.protocol !== "http:" && parsedTarget.protocol !== "https:") {
    throw new ApiClientError(`Unsupported artifact URL protocol: ${parsedTarget.protocol}`, {
      status: 0,
      code: "INVALID_URL",
    });
  }

  const sameOriginAsApi = isSameOriginUrl(parsedTarget.href, config.baseUrl);
  const method = opts.op?.method ?? "GET";

  const performDownload = async (allowRefresh: boolean): Promise<Response> => {
    if (sameOriginAsApi && allowRefresh && opts.refreshPath) {
      const initialSession = getAuthSession();
      if (initialSession && isSessionAccessExpired(initialSession)) {
        const refreshed = await attemptRefreshToken(config.baseUrl, opts.refreshPath);
        if (!refreshed) {
          throw buildSessionTerminatedError(401, 0);
        }
      }
    }

    const session = sameOriginAsApi ? getAuthSession() : null;
    const headers: Record<string, string> = {};
    if (sameOriginAsApi && session?.accessToken && !session.cookieMode) {
      headers.Authorization = `${session.tokenType ?? "Bearer"} ${session.accessToken}`;
    }

    const credentials: RequestCredentials = sameOriginAsApi
      ? session?.cookieMode
        ? "include"
        : "same-origin"
      : "omit";

    let res: Response;
    try {
      res = await fetch(parsedTarget.href, {
        method,
        headers,
        credentials,
        signal: opts.signal,
      });
    } catch (err) {
      if ((err as Error)?.name === "AbortError") throw err;
      throw new ApiClientError(
        sameOriginAsApi
          ? "Unable to reach the Control Plane API to download this artifact."
          : "Unable to download artifact from external storage URL.",
        { status: 0, code: "NETWORK_ERROR" },
      );
    }

    if (res.status === 401 && sameOriginAsApi) {
      if (allowRefresh && opts.refreshPath && session) {
        const refreshed = await attemptRefreshToken(config.baseUrl, opts.refreshPath);
        if (refreshed) {
          return performDownload(false);
        }
        throw buildSessionTerminatedError(401);
      }
      if (session) {
        markSessionTerminated("expired", "Your session expired. Sign in again to continue.");
      }
    }

    return res;
  };

  const res = await performDownload(true);
  if (!res.ok) {
    let parsed: unknown = null;
    try {
      const text = await res.text();
      if (text) {
        try {
          parsed = JSON.parse(text);
        } catch {
          parsed = text;
        }
      }
    } catch {
      parsed = null;
    }
    throw new ApiClientError(extractErrorMessage(parsed, res.status), {
      status: res.status,
      requestId: res.headers.get("x-request-id") ?? undefined,
    });
  }

  return res.blob();
};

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
    credentials: "omit",
  });
  if (!data || typeof data !== "object" || !data.paths) {
    throw new ApiClientError(
      `Endpoint ${config.openApiPath} did not return a valid OpenAPI 3.x document.`,
      { status: 502, code: "INVALID_OPENAPI" },
    );
  }
  return data;
};

const HEALTHY_STATUS_VALUES = new Set([
  "ok",
  "healthy",
  "up",
  "pass",
  "passing",
  "ready",
  "alive",
  "live",
  "connected",
  "normal",
]);

const UNHEALTHY_STATUS_VALUES = new Set([
  "degraded",
  "warn",
  "warning",
  "partial",
  "maintenance",
  "unhealthy",
  "error",
  "err",
  "fail",
  "failed",
  "down",
  "critical",
  "not_ready",
  "not-ready",
  "unavailable",
]);

const hasFailingNestedCheck = (checks: unknown): string | null => {
  if (!checks || typeof checks !== "object" || Array.isArray(checks)) return null;
  for (const [name, entry] of Object.entries(checks as Record<string, unknown>)) {
    if (typeof entry === "string") {
      const lower = entry.trim().toLowerCase();
      if (UNHEALTHY_STATUS_VALUES.has(lower)) return `${name}: ${entry}`;
    } else if (entry && typeof entry === "object" && !Array.isArray(entry)) {
      const obj = entry as Record<string, unknown>;
      if (obj.ok === false || obj.healthy === false) return `${name}: unhealthy`;
      const rawStatus = obj.status ?? obj.state ?? obj.health;
      if (typeof rawStatus === "string" && UNHEALTHY_STATUS_VALUES.has(rawStatus.trim().toLowerCase())) {
        return `${name}: ${rawStatus}`;
      }
    }
  }
  return null;
};

export const classifyHealthPayload = (
  payload: unknown,
  httpStatus: number,
  latencyMs: number,
): Pick<HealthProbeResult, "status" | "message" | "payload"> => {
  // Empty 2xx responses (e.g. 204 No Content from /livez) are healthy
  if (payload === null || payload === undefined || payload === "") {
    return {
      status: "connected",
      message: `HTTP ${httpStatus} (${latencyMs} ms)`,
    };
  }

  if (typeof payload === "string") {
    const trimmed = payload.trim();
    const lower = trimmed.toLowerCase();
    if (/^<!doctype|^<html/i.test(trimmed)) {
      return {
        status: "degraded",
        message: `HTTP ${httpStatus}: health endpoint returned HTML instead of health status`,
      };
    }
    if (HEALTHY_STATUS_VALUES.has(lower)) {
      return {
        status: "connected",
        message: `${trimmed} · HTTP ${httpStatus} (${latencyMs} ms)`,
      };
    }
    return {
      status: "degraded",
      message: `HTTP ${httpStatus}: unexpected health response "${redactSensitiveTokenText(trimmed.slice(0, 80))}"`,
    };
  }

  if (typeof payload !== "object" || Array.isArray(payload)) {
    return {
      status: "degraded",
      message: `HTTP ${httpStatus}: unexpected health payload format`,
    };
  }

  const obj = payload as Record<string, unknown>;
  const rawStatus = obj.status ?? obj.state ?? obj.health;
  const normalizedStatus = typeof rawStatus === "string" ? rawStatus.trim().toLowerCase() : undefined;

  if (obj.ok === false || obj.healthy === false) {
    return {
      status: "degraded",
      message: `Health check reported unhealthy (HTTP ${httpStatus})`,
      payload: obj,
    };
  }

  if (normalizedStatus && UNHEALTHY_STATUS_VALUES.has(normalizedStatus)) {
    return {
      status: "degraded",
      message: `Health status "${String(rawStatus)}" (HTTP ${httpStatus})`,
      payload: obj,
    };
  }

  const failingCheck =
    hasFailingNestedCheck(obj.checks) ??
    hasFailingNestedCheck(obj.components) ??
    hasFailingNestedCheck(obj.dependencies);
  if (failingCheck) {
    return {
      status: "degraded",
      message: `Degraded check (${failingCheck}) · HTTP ${httpStatus}`,
      payload: obj,
    };
  }

  if (
    (normalizedStatus && HEALTHY_STATUS_VALUES.has(normalizedStatus)) ||
    obj.ok === true ||
    obj.healthy === true
  ) {
    return {
      status: "connected",
      message: normalizedStatus
        ? `${String(rawStatus)} · HTTP ${httpStatus} (${latencyMs} ms)`
        : `HTTP ${httpStatus} (${latencyMs} ms)`,
      payload: obj,
    };
  }

  return {
    status: "degraded",
    message: `HTTP ${httpStatus}: health response missing recognized status field`,
    payload: obj,
  };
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
    const res = await apiRequest<unknown>(targetPath, {
      method: "GET",
      signal,
      skipAuth: true,
      skipRefresh: true,
      credentials: "omit",
    });
    const classified = classifyHealthPayload(res.data, res.status, res.latencyMs);
    return {
      ...classified,
      httpStatus: res.status,
      latencyMs: res.latencyMs,
      checkedAt,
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
      obj.items ??
      obj.data ??
      obj.results ??
      obj.records ??
      obj.experiments ??
      obj.runs ??
      obj.models ??
      obj.versions ??
      obj.artifacts ??
      obj.candidates ??
      obj.evaluations ??
      obj.releases ??
      obj.exports ??
      obj.deployments ??
      obj.rollbacks ??
      obj.environments ??
      obj.predictions ??
      obj.metrics ??
      obj.alerts ??
      obj.jobs ??
      obj.tasks ??
      obj.audit_logs ??
      obj.auditLogs ??
      obj.logs ??
      obj.events ??
      obj.users;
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
