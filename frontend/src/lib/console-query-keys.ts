export const consoleQueryKeys = {
  all: () => ["console"] as const,
  openapi: (baseUrl: string, openApiPath: string) =>
    ["console", "openapi", baseUrl, openApiPath] as const,
  health: (baseUrl: string, healthPath: string) =>
    ["console", "health", baseUrl, healthPath] as const,
  environments: (baseUrl: string, path?: string) =>
    ["console", "environments", baseUrl, path] as const,
  collectionPrefix: (baseUrl: string, key: string) =>
    ["console", "collection", baseUrl, key] as const,
  collection: (
    baseUrl: string,
    key: string,
    operationId?: string,
    queryParams?: Record<string, string | number | boolean | undefined | null>,
  ) => ["console", "collection", baseUrl, key, operationId, queryParams] as const,
  detailPrefix: (baseUrl: string, key: string) =>
    ["console", "detail", baseUrl, key] as const,
  detail: (
    baseUrl: string,
    key: string,
    operationId?: string,
    resolvedParams?: Record<string, string | number>,
  ) => ["console", "detail", baseUrl, key, operationId, resolvedParams] as const,
  allCollections: () => ["console", "collection"] as const,
  allDetails: () => ["console", "detail"] as const,
  allEnvironments: () => ["console", "environments"] as const,
  allEvalJobs: () => ["console", "eval-job"] as const,
};

/**
 * Builds targeted invalidation query keys for a backend mutation without
 * triggering a global ["console"] invalidation (which would unnecessarily
 * refetch /openapi.json, /health, and unrelated collections/details).
 */
export const buildMutationInvalidationKeys = (
  baseUrl: string,
  collectionKeys: string[],
  detailKeys: string[] = [],
): ReadonlyArray<readonly unknown[]> => {
  const keys: Array<readonly unknown[]> = [];
  const seen = new Set<string>();

  for (const key of collectionKeys) {
    if (!key) continue;
    const qk = consoleQueryKeys.collectionPrefix(baseUrl, key);
    const sig = JSON.stringify(qk);
    if (!seen.has(sig)) {
      seen.add(sig);
      keys.push(qk);
    }
  }

  for (const key of detailKeys) {
    if (!key) continue;
    const qk = consoleQueryKeys.detailPrefix(baseUrl, key);
    const sig = JSON.stringify(qk);
    if (!seen.has(sig)) {
      seen.add(sig);
      keys.push(qk);
    }
  }

  return keys;
};
