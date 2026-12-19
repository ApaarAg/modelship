/* eslint-disable */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  clearStoredApiConfig,
  loadApiConfig,
  saveApiConfig,
  type ApiRuntimeConfig,
} from "@/services/api-config";
import {
  apiRequest,
  buildLoginRequest,
  fetchOpenApiSpec,
  normalizeCollectionPayload,
  probeApiHealth,
} from "@/services/api-client";
import { consoleQueryKeys } from "@/lib/console-query-keys";
import {
  getAuthGeneration,
  getAuthSnapshot,
  markSessionTerminated,
  parseAuthUser,
  setAuthSession,
  subscribeAuthSession,
  updateAuthSessionIfCurrent,
  type AuthStateSnapshot,
} from "@/services/auth-store";
import { discoverCapabilities } from "@/services/openapi-discovery";
import { getRolePermissions, type RolePermissions } from "@/lib/rbac";
import type {
  AuthLifecycleStatus,
  AuthSession,
  DiscoveredCapabilities,
  GenericRecord,
  HealthProbeResult,
  OpenApiDocument,
} from "@/types/console";

export interface ActivityNotice {
  id: string;
  title: string;
  detail: string;
  timestamp: string;
  kind: "info" | "success" | "error";
}

interface ConsoleEnvironmentValue {
  config: ApiRuntimeConfig;
  updateConfig: (next: {
    baseUrl: string;
    inferenceBaseUrl?: string;
    openApiPath?: string;
    healthPath?: string;
  }) => void;
  resetConfig: () => void;
  openApiDoc: OpenApiDocument | null;
  openApiError: Error | null;
  isLoadingSpec: boolean;
  refetchSpec: () => Promise<void>;
  capabilities: DiscoveredCapabilities;
  health: HealthProbeResult;
  isCheckingHealth: boolean;
  refetchHealth: () => Promise<void>;
  session: AuthSession | null;
  authStatus: AuthLifecycleStatus;
  authReason?: string;
  permissions: RolePermissions;
  loginWithCredentials: (usernameOrEmail: string, password: string) => Promise<void>;
  logoutSession: () => Promise<void>;
  availableEnvironments: string[];
  selectedEnvironment: string;
  setSelectedEnvironment: (env: string) => void;
  notices: ActivityNotice[];
  pushNotice: (notice: Omit<ActivityNotice, "id" | "timestamp">) => void;
  clearNotices: () => void;
}

const ConsoleEnvironmentContext = createContext<ConsoleEnvironmentValue | null>(null);

export const ConsoleEnvironmentProvider = ({ children }: { children: ReactNode }) => {
  const queryClient = useQueryClient();
  const [config, setConfig] = useState<ApiRuntimeConfig>(() => loadApiConfig());
  const [authState, setAuthState] = useState<AuthStateSnapshot>(() => getAuthSnapshot());
  const [selectedEnvironment, setSelectedEnvironment] = useState<string>("all");
  const [notices, setNotices] = useState<ActivityNotice[]>([]);
  const prevAuthStatusRef = useRef<AuthLifecycleStatus>(authState.status);
  const meSyncedGenRef = useRef<number>(-1);

  useEffect(() => {
    return subscribeAuthSession(setAuthState);
  }, []);

  const pushNotice = useCallback((notice: Omit<ActivityNotice, "id" | "timestamp">) => {
    setNotices((prev) => [
      {
        ...notice,
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        timestamp: new Date().toISOString(),
      },
      ...prev.slice(0, 24),
    ]);
  }, []);

  const clearNotices = useCallback(() => setNotices([]), []);

  const invalidateAuthenticatedQueries = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: consoleQueryKeys.allCollections() });
    queryClient.invalidateQueries({ queryKey: consoleQueryKeys.allDetails() });
    queryClient.invalidateQueries({ queryKey: consoleQueryKeys.allEnvironments() });
    queryClient.invalidateQueries({ queryKey: consoleQueryKeys.allEvalJobs() });
  }, [queryClient]);

  useEffect(() => {
    const prev = prevAuthStatusRef.current;
    prevAuthStatusRef.current = authState.status;
    if (prev === "authenticated" && (authState.status === "expired" || authState.status === "revoked")) {
      invalidateAuthenticatedQueries();
      pushNotice({
        kind: "error",
        title: authState.status === "revoked" ? "Session revoked" : "Session expired",
        detail: authState.reason ?? "Please sign in again to continue.",
      });
    }
  }, [authState.status, authState.reason, pushNotice, invalidateAuthenticatedQueries]);

  const specQuery = useQuery<OpenApiDocument, Error>({
    queryKey: ["console", "openapi", config.baseUrl, config.openApiPath],
    queryFn: ({ signal }) => fetchOpenApiSpec(signal),
    enabled: Boolean(config.baseUrl),
    retry: false,
    staleTime: 60_000,
  });

  const inferenceHealthQuery = useQuery<boolean>({
    queryKey: ["console", "inference-health", config.inferenceBaseUrl],
    queryFn: async ({ signal }) => {
      if (!config.inferenceBaseUrl) return false;
      try {
        const resp = await fetch(`${config.inferenceBaseUrl}/health/ready`, {
          method: "GET",
          signal,
        });
        if (!resp.ok) return false;
        const body = (await resp.json().catch(() => null)) as Record<string, unknown> | null;
        return Boolean(body?.ready === true || body?.status === "ready");
      } catch {
        return false;
      }
    },
    enabled: Boolean(config.inferenceBaseUrl),
    refetchInterval: config.inferenceBaseUrl ? 30_000 : false,
    retry: false,
  });

  const capabilities = useMemo(() => {
    const base = discoverCapabilities(specQuery.data ?? null);
    if (base.sections.playground.supported || !config.inferenceBaseUrl) {
      return base;
    }
    const playgroundStatus =
      inferenceHealthQuery.data === true
        ? { supported: true }
        : {
            supported: false,
            reason: inferenceHealthQuery.isFetching
              ? "Probing configured Inference Serving API..."
              : `Inference Serving API at ${config.inferenceBaseUrl} is unreachable or not ready.`,
          };
    return {
      ...base,
      sections: {
        ...base.sections,
        playground: playgroundStatus,
      },
    };
  }, [specQuery.data, config.inferenceBaseUrl, inferenceHealthQuery.data, inferenceHealthQuery.isFetching]);

  const effectiveHealthPath = capabilities.health?.path ?? config.healthPath;

  const healthQuery = useQuery<HealthProbeResult>({
    queryKey: ["console", "health", config.baseUrl, effectiveHealthPath],
    queryFn: ({ signal }) => probeApiHealth(effectiveHealthPath, signal),
    enabled: Boolean(config.baseUrl),
    refetchInterval: config.baseUrl ? 30_000 : false,
    retry: false,
  });

  // Only fetch environments when backend explicitly exposes an environments endpoint
  const envQuery = useQuery<string[]>({
    queryKey: ["console", "environments", config.baseUrl, capabilities.environments?.path],
    queryFn: async ({ signal }) => {
      if (!capabilities.environments) return [];
      const res = await apiRequest<unknown>(capabilities.environments.path, {
        method: capabilities.environments.method,
        signal,
        refreshPath: capabilities.auth.refresh?.path,
      });
      const { items } = normalizeCollectionPayload<GenericRecord>(res.data);
      const names = items
        .map((item) =>
          typeof item === "string"
            ? item
            : String(item.name ?? item.slug ?? item.environment ?? item.id ?? ""),
        )
        .filter(Boolean);
      return Array.from(new Set(names));
    },
    enabled: Boolean(config.baseUrl && capabilities.environments),
    retry: false,
    staleTime: 60_000,
  });

  const availableEnvironments = useMemo(() => envQuery.data ?? [], [envQuery.data]);

  // Sync /auth/me user identity once per authenticated session generation
  const meOp = capabilities.auth.me;
  const hasSession = Boolean(authState.session);
  const currentGen = getAuthGeneration();
  useEffect(() => {
    if (!config.baseUrl || !hasSession || !meOp) return;
    if (meSyncedGenRef.current === currentGen) return;
    const expectedGen = currentGen;
    meSyncedGenRef.current = expectedGen;

    let settled = false;
    const controller = new AbortController();
    apiRequest<Record<string, unknown>>(meOp.path, {
      method: meOp.method,
      signal: controller.signal,
      refreshPath: capabilities.auth.refresh?.path,
    })
      .then((res) => {
        settled = true;
        if (getAuthGeneration() !== expectedGen) return;
        const parsedUser = parseAuthUser(res.data);
        if (parsedUser) {
          updateAuthSessionIfCurrent(expectedGen, (latest) => ({ ...latest, user: parsedUser }));
        }
      })
      .catch((err: unknown) => {
        if ((err as Error)?.name === "AbortError") return;
        settled = true;
        if (getAuthGeneration() !== expectedGen) return;
        const status = err && typeof err === "object" && "status" in err ? (err as { status: number }).status : 0;
        if (status === 401) {
          markSessionTerminated("expired", "Identity check failed. Sign in again.");
        } else if (status === 403) {
          // 403 Forbidden means the user is authenticated but lacks permission
          // for this endpoint; do not terminate the session.
          pushNotice({
            kind: "error",
            title: "Identity endpoint forbidden",
            detail: "Your account is signed in, but lacks permission to access the profile endpoint (HTTP 403).",
          });
        }
      });
    return () => {
      controller.abort();
      if (!settled && meSyncedGenRef.current === expectedGen) {
        meSyncedGenRef.current = -1;
      }
    };
  }, [config.baseUrl, hasSession, currentGen, meOp, capabilities.auth.refresh?.path, pushNotice]);

  const updateConfig = useCallback(
    (next: {
      baseUrl: string;
      inferenceBaseUrl?: string;
      openApiPath?: string;
      healthPath?: string;
    }) => {
      const updated = saveApiConfig(next);
      const baseUrlChanged = updated.baseUrl !== config.baseUrl;
      setConfig(updated);
      setSelectedEnvironment("all");
      if (baseUrlChanged) {
        // Never carry in-memory credentials or cached data from one Control Plane API to another
        meSyncedGenRef.current = -1;
        setAuthSession(null, { status: "unauthenticated" });
        queryClient.removeQueries({ queryKey: ["console"] });
      } else {
        queryClient.invalidateQueries({ queryKey: ["console", "openapi"] });
        queryClient.invalidateQueries({ queryKey: ["console", "health"] });
      }
    },
    [config.baseUrl, queryClient],
  );

  const resetConfig = useCallback(() => {
    const updated = clearStoredApiConfig();
    meSyncedGenRef.current = -1;
    setConfig(updated);
    setAuthSession(null);
    setSelectedEnvironment("all");
    queryClient.removeQueries({ queryKey: ["console"] });
  }, [queryClient]);

  const loginWithCredentials = useCallback(
    async (usernameOrEmail: string, password: string) => {
      const loginOp = capabilities.auth.login;
      if (!loginOp) {
        throw new Error(
          "Authentication login endpoint is not exposed by the connected backend OpenAPI specification.",
        );
      }

      const loginReq = buildLoginRequest(loginOp, usernameOrEmail, password, {
        usesCookies: capabilities.auth.usesCookies,
        baseUrl: config.baseUrl,
      });

      const res = await apiRequest<Record<string, unknown>>(loginOp.path, {
        method: loginOp.method,
        body: loginReq.body,
        headers: Object.keys(loginReq.headers).length > 0 ? loginReq.headers : undefined,
        credentials: loginReq.credentials,
        skipAuth: true,
        skipRefresh: true,
      });

      const payload =
        res.data && typeof res.data === "object" && !Array.isArray(res.data)
          ? res.data
          : {};
      const accessToken =
        (typeof payload.access_token === "string" && payload.access_token) ||
        (typeof payload.accessToken === "string" && payload.accessToken) ||
        (typeof payload.token === "string" && payload.token) ||
        "";

      const refreshToken =
        (typeof payload.refresh_token === "string" && payload.refresh_token) ||
        (typeof payload.refreshToken === "string" && payload.refreshToken) ||
        undefined;

      const expiresAt =
        typeof payload.expires_in === "number"
          ? Date.now() + payload.expires_in * 1000
          : undefined;

      const tokenType = typeof payload.token_type === "string" ? payload.token_type : "Bearer";
      let user = parseAuthUser(payload);
      let cookieMode = !accessToken;

      if (!accessToken && !user) {
        if (!capabilities.auth.me) {
          throw new Error("Login response did not include an access token or verified user session.");
        }
        // Verify HttpOnly cookie-only session against /me before storing authenticated state
        try {
          const meRes = await apiRequest<Record<string, unknown>>(capabilities.auth.me.path, {
            method: capabilities.auth.me.method,
            credentials: "include",
            skipRefresh: true,
          });
          user = parseAuthUser(meRes.data);
          if (!user) {
            throw new Error("Session verification endpoint returned no user identity.");
          }
          cookieMode = true;
        } catch (err) {
          setAuthSession(null, { status: "unauthenticated" });
          const detail = err instanceof Error ? err.message : "Session verification failed.";
          throw new Error(
            `Login succeeded without an access token, and cookie session verification failed: ${detail}`,
          );
        }
      } else if (accessToken && !user && capabilities.auth.me) {
        try {
          const meRes = await apiRequest<Record<string, unknown>>(capabilities.auth.me.path, {
            method: capabilities.auth.me.method,
            headers: { Authorization: `${tokenType} ${accessToken}` },
            skipAuth: true,
            skipRefresh: true,
          });
          user = parseAuthUser(meRes.data);
        } catch {
          // Bearer token was issued; allow session establishment while /me syncs
        }
      }

      const fetchedMeDuringLogin = Boolean(
        (!accessToken && !parseAuthUser(payload) && capabilities.auth.me) ||
          (accessToken && !parseAuthUser(payload) && capabilities.auth.me),
      );
      setAuthSession({
        accessToken,
        refreshToken,
        expiresAt,
        cookieMode,
        tokenType,
        user,
      });
      if (fetchedMeDuringLogin) {
        meSyncedGenRef.current = getAuthGeneration();
      }
      invalidateAuthenticatedQueries();
      pushNotice({
        kind: "success",
        title: "Signed in",
        detail: `Authenticated as ${user?.email ?? user?.username ?? usernameOrEmail} (${user?.role ?? "Viewer"}).`,
      });
    },
    [capabilities.auth.login, capabilities.auth.me, capabilities.auth.usesCookies, config.baseUrl, invalidateAuthenticatedQueries, pushNotice],
  );

  const logoutSession = useCallback(async () => {
    const logoutOp = capabilities.auth.logout;
    const current = getAuthSnapshot().session;
    try {
      if (logoutOp && current) {
        await apiRequest(logoutOp.path, {
          method: logoutOp.method,
          body: current.refreshToken ? { refresh_token: current.refreshToken } : undefined,
          credentials: current.cookieMode ? "include" : "same-origin",
          skipRefresh: true,
        });
      }
    } catch {
      // Always clear client session state on logout
    } finally {
      setAuthSession(null, { status: "unauthenticated" });
      invalidateAuthenticatedQueries();
      pushNotice({
        kind: "info",
        title: "Signed out",
        detail: "In-memory session credentials cleared.",
      });
    }
  }, [capabilities.auth.logout, invalidateAuthenticatedQueries, pushNotice]);

  const health: HealthProbeResult = useMemo(() => {
    if (!config.baseUrl) {
      return {
        status: "unconfigured",
        checkedAt: new Date().toISOString(),
        message: "No API endpoint configured",
      };
    }
    if (healthQuery.isFetching && !healthQuery.data) {
      return {
        status: "checking",
        checkedAt: new Date().toISOString(),
        message: "Probing Control Plane API...",
      };
    }
    return (
      healthQuery.data ?? {
        status: "unreachable",
        checkedAt: new Date().toISOString(),
        message: "Health check unavailable",
      }
    );
  }, [config.baseUrl, healthQuery.data, healthQuery.isFetching]);

  const permissions = useMemo(
    () => getRolePermissions(authState.session?.user ?? null),
    [authState.session?.user],
  );

  const refetchSpec = useCallback(async () => {
    await specQuery.refetch();
  }, [specQuery]);

  const refetchHealth = useCallback(async () => {
    await Promise.all([
      healthQuery.refetch(),
      config.inferenceBaseUrl ? inferenceHealthQuery.refetch() : Promise.resolve(),
    ]);
  }, [healthQuery, inferenceHealthQuery, config.inferenceBaseUrl]);

  const value: ConsoleEnvironmentValue = useMemo(
    () => ({
      config,
      updateConfig,
      resetConfig,
      openApiDoc: specQuery.data ?? null,
      openApiError: specQuery.error ?? null,
      isLoadingSpec: specQuery.isFetching,
      refetchSpec,
      capabilities,
      health,
      isCheckingHealth: healthQuery.isFetching,
      refetchHealth,
      session: authState.session,
      authStatus: authState.status,
      authReason: authState.reason,
      permissions,
      loginWithCredentials,
      logoutSession,
      availableEnvironments,
      selectedEnvironment,
      setSelectedEnvironment,
      notices,
      pushNotice,
      clearNotices,
    }),
    [
      config,
      updateConfig,
      resetConfig,
      specQuery.data,
      specQuery.error,
      specQuery.isFetching,
      refetchSpec,
      capabilities,
      health,
      healthQuery.isFetching,
      refetchHealth,
      authState.session,
      authState.status,
      authState.reason,
      permissions,
      loginWithCredentials,
      logoutSession,
      availableEnvironments,
      selectedEnvironment,
      notices,
      pushNotice,
      clearNotices,
    ],
  );

  return (
    <ConsoleEnvironmentContext.Provider value={value}>
      {children}
    </ConsoleEnvironmentContext.Provider>
  );
};

export const useConsoleEnvironment = () => {
  const ctx = useContext(ConsoleEnvironmentContext);
  if (!ctx) {
    throw new Error("useConsoleEnvironment must be used within ConsoleEnvironmentProvider");
  }
  return ctx;
};
