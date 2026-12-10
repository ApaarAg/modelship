import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import { ApiClientError, invokeOperation, normalizeCollectionPayload } from "@/services/api-client";
import type { GenericRecord, OpenApiOperation } from "@/types/console";

export function useBackendCollection<T extends GenericRecord = GenericRecord>(
  key: string,
  operation?: OpenApiOperation,
  queryParams?: Record<string, string | number | boolean | undefined | null>,
) {
  const { config, capabilities } = useConsoleEnvironment();

  const query = useQuery<{ items: T[]; total: number; raw: unknown; fetchedAt: string }, ApiClientError>({
    queryKey: ["console", "collection", config.baseUrl, key, operation?.id, queryParams],
    enabled: Boolean(config.baseUrl && operation),
    retry: false,
    queryFn: async ({ signal }) => {
      if (!operation) {
        return { items: [], total: 0, raw: null, fetchedAt: new Date().toISOString() };
      }
      const res = await invokeOperation<unknown>(operation, {
        query: queryParams,
        signal,
        refreshPath: capabilities.auth.refresh?.path,
      });
      const { items, total } = normalizeCollectionPayload<T>(res.data);
      return {
        items,
        total,
        raw: res.data,
        fetchedAt: new Date().toISOString(),
      };
    },
  });

  return query;
}

export function useBackendDetail<T extends GenericRecord = GenericRecord>(
  key: string,
  operation: OpenApiOperation | undefined,
  idOrParams: string | Record<string, string | number> | undefined,
  extraPathParams?: Record<string, string | number>,
) {
  const { config, capabilities } = useConsoleEnvironment();

  const resolvedParams: Record<string, string | number> | undefined =
    typeof idOrParams === "string"
      ? { id: idOrParams, ...(extraPathParams ?? {}) }
      : idOrParams
        ? { ...idOrParams, ...(extraPathParams ?? {}) }
        : undefined;

  const hasValidParams = Boolean(
    resolvedParams &&
      Object.values(resolvedParams).some((v) => v !== undefined && v !== null && String(v) !== ""),
  );

  return useQuery<{ data: T | null; fetchedAt: string }, ApiClientError>({
    queryKey: ["console", "detail", config.baseUrl, key, operation?.id, resolvedParams],
    enabled: Boolean(config.baseUrl && operation && hasValidParams),
    retry: false,
    queryFn: async ({ signal }) => {
      if (!operation || !resolvedParams) {
        return { data: null, fetchedAt: new Date().toISOString() };
      }
      const res = await invokeOperation<T>(operation, {
        pathParams: resolvedParams,
        signal,
        refreshPath: capabilities.auth.refresh?.path,
      });
      return { data: res.data ?? null, fetchedAt: new Date().toISOString() };
    },
  });
}

export function useBackendAction(invalidatePrefix: string[]) {
  const queryClient = useQueryClient();
  const { capabilities, pushNotice } = useConsoleEnvironment();

  return useMutation<
    { data: unknown; status: number; latencyMs: number; requestId?: string },
    ApiClientError,
    {
      op: OpenApiOperation;
      pathParams?: Record<string, string | number>;
      query?: Record<string, string | number | boolean | undefined | null>;
      body?: unknown;
      actionLabel: string;
    }
  >({
    mutationFn: async ({ op, pathParams, query, body }) => {
      return invokeOperation(op, {
        pathParams,
        query,
        body,
        refreshPath: capabilities.auth.refresh?.path,
      });
    },
    onSuccess: (res, vars) => {
      for (const prefix of invalidatePrefix) {
        queryClient.invalidateQueries({ queryKey: ["console", "collection", prefix] });
      }
      queryClient.invalidateQueries({ queryKey: ["console"] });
      pushNotice({
        kind: "success",
        title: vars.actionLabel,
        detail: `HTTP ${res.status} (${res.latencyMs} ms)`,
      });
    },
    onError: (err, vars) => {
      pushNotice({
        kind: "error",
        title: `${vars.actionLabel} failed`,
        detail: err.message,
      });
    },
  });
}

export const readField = (row: GenericRecord, ...keys: string[]): string => {
  for (const key of keys) {
    const val = row[key];
    if (val !== undefined && val !== null && val !== "") {
      if (typeof val === "object") return JSON.stringify(val);
      return String(val);
    }
  }
  return "—";
};

export const formatTimestamp = (raw: unknown): string => {
  if (typeof raw !== "string" && typeof raw !== "number") return "—";
  const d = new Date(raw);
  if (Number.isNaN(d.getTime())) return String(raw);
  return d.toISOString().replace("T", " ").slice(0, 19) + "Z";
};

export const downloadBackendArtifact = async (
  op: OpenApiOperation | undefined,
  artifactId: string,
  filename: string,
  extraParams?: Record<string, string | number>,
  directUrl?: string,
): Promise<void> => {
  const { loadApiConfig } = await import("@/services/api-config");
  const { getAuthSession } = await import("@/services/auth-store");
  const { fillOperationPath } = await import("@/services/openapi-discovery");

  let targetUrl = directUrl;
  if (!targetUrl && op) {
    const config = loadApiConfig();
    if (!config.baseUrl) throw new Error("Control Plane API URL is not configured.");
    const resolved = fillOperationPath(op.path, {
      artifact_id: artifactId,
      id: artifactId,
      ...(extraParams ?? {}),
    });
    targetUrl = `${config.baseUrl}${resolved.startsWith("/") ? resolved : `/${resolved}`}`;
  }

  if (!targetUrl) {
    throw new Error("No backend artifact download endpoint exposed in /openapi.json.");
  }

  const session = getAuthSession();
  const headers: Record<string, string> = {};
  if (session?.accessToken && !session.cookieMode) {
    headers.Authorization = `${session.tokenType ?? "Bearer"} ${session.accessToken}`;
  }

  const res = await fetch(targetUrl, {
    method: op?.method ?? "GET",
    headers,
    credentials: session?.cookieMode ? "include" : "same-origin",
  });
  if (!res.ok) {
    throw new Error(`Artifact download failed with HTTP ${res.status}`);
  }
  const blob = await res.blob();
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
};
