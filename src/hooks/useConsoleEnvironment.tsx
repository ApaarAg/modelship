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
  fetchOpenApiSpec,
  normalizeCollectionPayload,
  probeApiHealth,
} from "@/services/api-client";
import {
  getAuthSnapshot,
  markSessionTerminated,
  parseAuthUser,
  setAuthSession,
  subscribeAuthSession,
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
  updateConfig: (next: { baseUrl: string; openApiPath?: string; healthPath?: string }) => void;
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

  useEffect(() => {
    const prev = prevAuthStatusRef.current;
    prevAuthStatusRef.current = authState.status;
    if (prev === "authenticated" && (authState.status === "expired" || authState.status === "revoked")) {
      queryClient.invalidateQueries({ queryKey: ["console"] });
      pushNotice({
        kind: "error",
        title: authState.status === "revoked" ? "Session revoked" : "Session expired",
        detail: authState.reason ?? "Please sign in again to continue.",
      });
    }
  }, [authState.status, authState.reason, pushNotice, queryClient]);

  const specQuery = useQuery<OpenApiDocument, Error>({
    queryKey: ["console", "openapi", config.baseUrl, config.openApiPath],
    queryFn: ({ signal }) => fetchOpenApiSpec(signal),
    enabled: Boolean(config.baseUrl),
    retry: false,
    staleTime: 60_000,
  });

  const capabilities = useMemo(
    () => discoverCapabilities(specQuery.data ?? null),
    [specQuery.data],
  );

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

  // Sync /auth/me user identity when a session exists and backend exposes /me
  const meOp = capabilities.auth.me;
  useEffect(() => {
    if (!config.baseUrl || !authState.session || !meOp) return;
    const controller = new AbortController();
    apiRequest<Record<string, unknown>>(meOp.path, {
      method: meOp.method,
      signal: controller.signal,
      refreshPath: capabilities.auth.refresh?.path,
    })
      .then((res) => {
        const parsedUser = parseAuthUser(res.data);
        const latest = getAuthSnapshot().session;
        if (parsedUser && latest) {
          setAuthSession({ ...latest, user: parsedUser });
        }
      })
      .catch((err: unknown) => {
        const status = err && typeof err === "object" && "status" in err ? (err as { status: number }).status : 0;
        if (status === 401 || status === 403) {
          markSessionTerminated("expired", "Identity check failed. Sign in again.");
        }
      });
    return () => controller.abort();
  }, [config.baseUrl, authState.session?.accessToken, authState.session?.cookieMode, meOp, capabilities.auth.refresh?.path]);

  const updateConfig = useCallback(
    (next: { baseUrl: string; openApiPath?: string; healthPath?: string }) => {
      const updated = saveApiConfig(next);
      setConfig(updated);
      setSelectedEnvironment("all");
      queryClient.invalidateQueries({ queryKey: ["console"] });
    },
    [queryClient],
  );

  const resetConfig = useCallback(() => {
    const updated = clearStoredApiConfig();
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

      const useForm = loginOp.requestBodyContentType === "application/x-www-form-urlencoded";
      const bodyPayload = useForm
        ? new URLSearchParams({ username: usernameOrEmail, password }).toString()
        : {
            email: usernameOrEmail,
            username: usernameOrEmail,
            password,
          };

      const res = await apiRequest<Record<string, unknown>>(loginOp.path, {
        method: loginOp.method,
        body: bodyPayload,
        headers: useForm ? { "Content-Type": "application/x-www-form-urlencoded" } : undefined,
        skipAuth: true,
        skipRefresh: true,
      });

      const payload = res.data ?? {};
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

      let user = parseAuthUser(payload);

      // Support HttpOnly cookie sessions if backend authenticates without returning bearer tokens in JSON
      const cookieMode = !accessToken && Boolean(user);
      if (!accessToken && !cookieMode) {
        throw new Error("Login response did not include an access token or verified user session.");
      }

      if (!user && capabilities.auth.me) {
        setAuthSession({
          accessToken,
          refreshToken,
          expiresAt,
          cookieMode,
          tokenType: "Bearer",
          user: null,
        });
        try {
          const meRes = await apiRequest<Record<string, unknown>>(capabilities.auth.me.path, {
            method: capabilities.auth.me.method,
          });
          user = parseAuthUser(meRes.data);
        } catch {
          // Proceed with authenticated session while awaiting /me
        }
      }

      setAuthSession({
        accessToken,
        refreshToken,
        expiresAt,
        cookieMode,
        tokenType: typeof payload.token_type === "string" ? payload.token_type : "Bearer",
        user,
      });
      queryClient.invalidateQueries({ queryKey: ["console"] });
      pushNotice({
        kind: "success",
        title: "Signed in",
        detail: `Authenticated as ${user?.email ?? user?.username ?? usernameOrEmail} (${user?.role ?? "Viewer"}).`,
      });
    },
    [capabilities.auth.login, capabilities.auth.me, pushNotice, queryClient],
  );

  const logoutSession = useCallback(async () => {
    const logoutOp = capabilities.auth.logout;
    const current = getAuthSnapshot().session;
    try {
      if (logoutOp && current) {
        await apiRequest(logoutOp.path, {
          method: logoutOp.method,
          body: current.refreshToken ? { refresh_token: current.refreshToken } : undefined,
          skipRefresh: true,
        });
      }
    } catch {
      // Always clear client session state on logout
    } finally {
      setAuthSession(null, { status: "unauthenticated" });
      queryClient.invalidateQueries({ queryKey: ["console"] });
      pushNotice({
        kind: "info",
        title: "Signed out",
        detail: "In-memory session credentials cleared.",
      });
    }
  }, [capabilities.auth.logout, pushNotice, queryClient]);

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

  const value: ConsoleEnvironmentValue = {
    config,
    updateConfig,
    resetConfig,
    openApiDoc: specQuery.data ?? null,
    openApiError: specQuery.error ?? null,
    isLoadingSpec: specQuery.isFetching,
    refetchSpec: async () => {
      await specQuery.refetch();
    },
    capabilities,
    health,
    isCheckingHealth: healthQuery.isFetching,
    refetchHealth: async () => {
      await healthQuery.refetch();
    },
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
  };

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
