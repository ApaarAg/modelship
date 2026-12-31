import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import {
  buildMutationInvalidationKeys,
  consoleQueryKeys,
} from "@/lib/console-query-keys";
import {
  ApiClientError,
  fetchArtifactBlob,
  invokeOperation,
  normalizeCollectionPayload,
  sanitizeDownloadFilename,
} from "@/services/api-client";
import type { GenericRecord, OpenApiOperation } from "@/types/console";

export function useBackendCollection<T extends GenericRecord = GenericRecord>(
  key: string,
  operation?: OpenApiOperation,
  queryParams?: Record<string, string | number | boolean | undefined | null>,
) {
  const { config, capabilities } = useConsoleEnvironment();

  const query = useQuery<{ items: T[]; total: number; raw: unknown; fetchedAt: string }, ApiClientError>({
    queryKey: consoleQueryKeys.collection(config.baseUrl, key, operation?.id, queryParams),
    enabled: Boolean(config.baseUrl && operation),
    staleTime: 15_000,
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
    queryKey: consoleQueryKeys.detail(config.baseUrl, key, operation?.id, resolvedParams),
    enabled: Boolean(config.baseUrl && operation && hasValidParams),
    staleTime: 15_000,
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

export function useBackendAction(invalidatePrefix: string[], invalidateDetailKeys: string[] = []) {
  const queryClient = useQueryClient();
  const { config, capabilities, pushNotice } = useConsoleEnvironment();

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
      const targetKeys = buildMutationInvalidationKeys(
        config.baseUrl,
        invalidatePrefix,
        invalidateDetailKeys,
      );
      for (const queryKey of targetKeys) {
        queryClient.invalidateQueries({ queryKey });
      }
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
  options?: { refreshPath?: string; signal?: AbortSignal },
): Promise<void> => {
  const blob = await fetchArtifactBlob({
    op,
    artifactId,
    extraParams,
    directUrl,
    refreshPath: options?.refreshPath,
    signal: options?.signal,
  });
  const safeName = sanitizeDownloadFilename(filename);
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = safeName;
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
  }
};
