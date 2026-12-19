import type {
  CapabilityBinding,
  ConsoleSectionKey,
  DiscoveredCapabilities,
  OpenApiDocument,
  OpenApiOperation,
  OpenApiParameter,
} from "../types/console";

const HTTP_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"] as const;
const MAX_SCHEMA_DEPTH = 16;

const unescapeJsonPointer = (token: string): string =>
  token.replace(/~1/g, "/").replace(/~0/g, "~");

const isNullOnlySchema = (schema: unknown): boolean => {
  if (!schema || typeof schema !== "object") return false;
  const s = schema as Record<string, unknown>;
  if (s.type === "null") return true;
  if (Array.isArray(s.type) && s.type.length === 1 && s.type[0] === "null") return true;
  return false;
};

const mergeAllOfSchemas = (
  branches: Array<Record<string, unknown>>,
): Record<string, unknown> => {
  const mergedProperties: Record<string, unknown> = {};
  const requiredSet = new Set<string>();
  let hasProperties = false;
  let mergedType: unknown;
  const extras: Record<string, unknown> = {};

  for (const branch of branches) {
    if (branch.properties && typeof branch.properties === "object" && !Array.isArray(branch.properties)) {
      hasProperties = true;
      for (const [k, v] of Object.entries(branch.properties as Record<string, unknown>)) {
        mergedProperties[k] = v;
      }
    }
    if (Array.isArray(branch.required)) {
      for (const r of branch.required) {
        if (typeof r === "string") requiredSet.add(r);
      }
    }
    if (branch.type !== undefined && mergedType === undefined) {
      mergedType = branch.type;
    }
    for (const [k, v] of Object.entries(branch)) {
      if (k !== "properties" && k !== "required" && k !== "type" && k !== "allOf" && extras[k] === undefined) {
        extras[k] = v;
      }
    }
  }

  const out: Record<string, unknown> = { ...extras };
  if (mergedType !== undefined) {
    out.type = mergedType;
  } else if (hasProperties) {
    out.type = "object";
  }
  if (hasProperties) {
    out.properties = mergedProperties;
  }
  if (requiredSet.size > 0) {
    out.required = Array.from(requiredSet);
  }
  return out;
};

const resolveRef = (
  node: unknown,
  schemas: Record<string, Record<string, unknown>> | undefined,
  seen = new Set<string>(),
  depth = 0,
): Record<string, unknown> | undefined => {
  if (!node || typeof node !== "object" || Array.isArray(node)) return undefined;
  if (depth > MAX_SCHEMA_DEPTH) return node as Record<string, unknown>;

  const obj = node as Record<string, unknown>;
  let base: Record<string, unknown> = obj;

  if (typeof obj.$ref === "string" && schemas) {
    const prefix = "#/components/schemas/";
    if (obj.$ref.startsWith(prefix)) {
      const refName = unescapeJsonPointer(obj.$ref.slice(prefix.length));
      if (seen.has(refName)) {
        const { $ref: _ignored, ...siblings } = obj;
        return { type: "object", title: refName, ...siblings };
      }
      const target = schemas[refName];
      if (target) {
        const nextSeen = new Set(seen);
        nextSeen.add(refName);
        const resolvedTarget = resolveRef(target, schemas, nextSeen, depth + 1) ?? { type: "object" };
        // OpenAPI 3.1 allows sibling keywords alongside $ref
        const { $ref: _ignored, ...siblings } = obj;
        if (Object.keys(siblings).length > 0) {
          base = { ...resolvedTarget, ...siblings };
        } else {
          base = resolvedTarget;
        }
      }
    }
  }

  const result: Record<string, unknown> = { ...base };

  if (Array.isArray(base.allOf)) {
    const resolvedAllOf = base.allOf
      .map((entry) => resolveRef(entry, schemas, new Set(seen), depth + 1))
      .filter((entry): entry is Record<string, unknown> => Boolean(entry));
    result.allOf = resolvedAllOf;
    const merged = mergeAllOfSchemas(resolvedAllOf);
    // Preserve outer properties / required overriding merged allOf base fields
    if (merged.type !== undefined && result.type === undefined) {
      result.type = merged.type;
    }
    if (merged.properties && typeof merged.properties === "object") {
      const outerProps =
        base.properties && typeof base.properties === "object" && !Array.isArray(base.properties)
          ? (base.properties as Record<string, unknown>)
          : {};
      result.properties = { ...(merged.properties as Record<string, unknown>), ...outerProps };
    }
    if (Array.isArray(merged.required)) {
      const outerReq = Array.isArray(base.required)
        ? base.required.filter((r): r is string => typeof r === "string")
        : [];
      result.required = Array.from(new Set([...(merged.required as string[]), ...outerReq]));
    }
  }

  for (const combiner of ["oneOf", "anyOf"] as const) {
    if (Array.isArray(base[combiner])) {
      const resolvedBranches = (base[combiner] as unknown[])
        .map((entry) => resolveRef(entry, schemas, new Set(seen), depth + 1))
        .filter((entry): entry is Record<string, unknown> => Boolean(entry));
      result[combiner] = resolvedBranches;

      const nonNullBranches = resolvedBranches.filter((b) => !isNullOnlySchema(b));
      const hasNullBranch = nonNullBranches.length < resolvedBranches.length;
      if (hasNullBranch && nonNullBranches.length === 1) {
        const single = nonNullBranches[0];
        if (result.type === undefined && single.type !== undefined) result.type = single.type;
        if (result.format === undefined && single.format !== undefined) result.format = single.format;
        if (result.enum === undefined && single.enum !== undefined) result.enum = single.enum;
        if (result.properties === undefined && single.properties !== undefined) {
          result.properties = single.properties;
        }
        if (result.required === undefined && single.required !== undefined) {
          result.required = single.required;
        }
        if (result.items === undefined && single.items !== undefined) {
          result.items = single.items;
        }
        if (result.additionalProperties === undefined && single.additionalProperties !== undefined) {
          result.additionalProperties = single.additionalProperties;
        }
        result.nullable = true;
      }
    }
  }

  if (result.properties && typeof result.properties === "object" && !Array.isArray(result.properties)) {
    const resolvedProps: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(result.properties as Record<string, unknown>)) {
      resolvedProps[k] = resolveRef(v, schemas, new Set(seen), depth + 1) ?? v;
    }
    result.properties = resolvedProps;
  }

  if (result.items && typeof result.items === "object" && !Array.isArray(result.items)) {
    result.items = resolveRef(result.items, schemas, new Set(seen), depth + 1) ?? result.items;
  }

  if (Array.isArray(result.prefixItems)) {
    result.prefixItems = result.prefixItems.map(
      (entry) => resolveRef(entry, schemas, new Set(seen), depth + 1) ?? entry,
    );
  }

  if (
    result.additionalProperties &&
    typeof result.additionalProperties === "object" &&
    !Array.isArray(result.additionalProperties)
  ) {
    result.additionalProperties =
      resolveRef(result.additionalProperties, schemas, new Set(seen), depth + 1) ??
      result.additionalProperties;
  }

  return result;
};

export const parseOpenApiDocument = (doc: OpenApiDocument | null | undefined): OpenApiOperation[] => {
  if (!doc || !doc.paths || typeof doc.paths !== "object") return [];
  const schemas = doc.components?.schemas;
  const rootSecurity = Array.isArray(doc.security) ? doc.security : undefined;
  const ops: OpenApiOperation[] = [];

  for (const [path, methodsObj] of Object.entries(doc.paths)) {
    if (!methodsObj || typeof methodsObj !== "object") continue;
    const pathParams = Array.isArray((methodsObj as Record<string, unknown>).parameters)
      ? ((methodsObj as Record<string, unknown>).parameters as Array<Record<string, unknown>>)
      : [];

    for (const methodKey of Object.keys(methodsObj)) {
      const upper = methodKey.toUpperCase();
      if (!(HTTP_METHODS as readonly string[]).includes(upper)) continue;
      const op = methodsObj[methodKey];
      if (!op || typeof op !== "object") continue;

      const rawParams = [
        ...pathParams,
        ...(Array.isArray(op.parameters) ? (op.parameters as Array<Record<string, unknown>>) : []),
      ];
      const parameters: OpenApiParameter[] = rawParams
        .filter((p) => typeof p?.name === "string" && typeof p?.in === "string")
        .map((p) => ({
          name: String(p.name),
          in: p.in as OpenApiParameter["in"],
          required: Boolean(p.required),
          description: typeof p.description === "string" ? p.description : undefined,
          schema: resolveRef(p.schema, schemas),
        }));

      let requestBodySchema: Record<string, unknown> | undefined;
      let requestBodyContentType: string | undefined;
      let requestBodyRequired = false;
      const reqBody = op.requestBody as Record<string, unknown> | undefined;
      if (reqBody && typeof reqBody === "object") {
        requestBodyRequired = Boolean(reqBody.required);
        const content = reqBody.content as Record<string, Record<string, unknown>> | undefined;
        if (content) {
          const preferredType =
            content["application/json"]
              ? "application/json"
              : content["application/x-www-form-urlencoded"]
                ? "application/x-www-form-urlencoded"
                : content["multipart/form-data"]
                  ? "multipart/form-data"
                  : Object.keys(content)[0];
          if (preferredType) {
            requestBodyContentType = preferredType;
            requestBodySchema = resolveRef(content[preferredType]?.schema, schemas);
          }
        }
      }

      const responses: OpenApiOperation["responses"] = {};
      if (op.responses && typeof op.responses === "object") {
        for (const [code, resp] of Object.entries(op.responses as Record<string, Record<string, unknown>>)) {
          const respContent = resp?.content as Record<string, Record<string, unknown>> | undefined;
          const jsonSchema = respContent?.["application/json"]?.schema;
          responses[code] = {
            description: typeof resp?.description === "string" ? resp.description : undefined,
            schema: resolveRef(jsonSchema, schemas),
          };
        }
      }

      // OpenAPI 3.x: operation.security overrides root doc.security; empty array [] opts out explicitly
      const effectiveSecurity = Array.isArray(op.security) ? op.security : rootSecurity;
      const requiresAuth = Array.isArray(effectiveSecurity) ? effectiveSecurity.length > 0 : false;

      ops.push({
        id: `${upper}:${path}`,
        path,
        method: upper as OpenApiOperation["method"],
        operationId: typeof op.operationId === "string" ? op.operationId : undefined,
        summary: typeof op.summary === "string" ? op.summary : undefined,
        description: typeof op.description === "string" ? op.description : undefined,
        tags: Array.isArray(op.tags) ? op.tags.map(String) : [],
        parameters,
        requestBodySchema,
        requestBodyContentType,
        requestBodyRequired,
        requiresAuth,
        responses,
      });
    }
  }

  return ops;
};

const hasPathParam = (path: string) => /\{[^}]+\}/.test(path);

const pickCollectionBinding = (
  ops: OpenApiOperation[],
  resourceSegment: string,
  actionHints: string[],
): CapabilityBinding => {
  const seg = resourceSegment.toLowerCase();
  const escapedSeg = seg.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const segmentRe = new RegExp(`/${escapedSeg}(?:/|$)`, "i");
  const matching = ops.filter((op) => segmentRe.test(op.path));

  const list = matching.find(
    (op) =>
      op.method === "GET" &&
      (op.path.toLowerCase().endsWith(`/${seg}`) || op.path.toLowerCase().endsWith(`/${seg}/`)),
  );

  const detailRe = new RegExp(`/${escapedSeg}/\\{[^}]+\\}/?$`, "i");
  const detail = matching.find((op) => op.method === "GET" && detailRe.test(op.path));

  const actions: Record<string, OpenApiOperation> = {};
  for (const op of matching) {
    if (op === list || op === detail) continue;
    const lowerPath = op.path.toLowerCase();
    for (const hint of actionHints) {
      if (lowerPath.endsWith(`/${hint}`)) {
        actions[hint] = op;
      } else if (lowerPath.includes(`/${hint}/`) && !actions[hint]) {
        actions[hint] = op;
      }
    }
    if (op.method === "POST" && (lowerPath.endsWith(`/${seg}`) || lowerPath.endsWith(`/${seg}/`))) {
      actions.create = op;
    }
  }

  return { list, detail, actions };
};

export const discoverCapabilities = (
  doc: OpenApiDocument | null | undefined,
): DiscoveredCapabilities => {
  if (!doc || !doc.paths) {
    const unavailable = {
      supported: false,
      reason: "Connect a running ModelShip Control Plane API in Settings to discover endpoints from /openapi.json.",
    };
    const emptyBinding = (): CapabilityBinding => ({ actions: {} });
    return {
      specLoaded: false,
      operations: [],
      auth: {},
      sections: {
        overview: { supported: true },
        experiments: unavailable,
        models: unavailable,
        candidates: unavailable,
        releases: unavailable,
        exports: unavailable,
        deployments: unavailable,
        rollbacks: unavailable,
        predictions: unavailable,
        monitoring: unavailable,
        alerts: unavailable,
        jobs: unavailable,
        playground: unavailable,
        "api-docs": unavailable,
        access: unavailable,
        settings: { supported: true },
      },
      bindings: {
        experiments: emptyBinding(),
        runs: emptyBinding(),
        models: emptyBinding(),
        candidates: emptyBinding(),
        artifacts: emptyBinding(),
        evaluations: emptyBinding(),
        releases: emptyBinding(),
        exports: emptyBinding(),
        promotions: emptyBinding(),
        deployments: emptyBinding(),
        rollbacks: emptyBinding(),
        predictions: emptyBinding(),
        monitoring: emptyBinding(),
        alerts: emptyBinding(),
        jobs: emptyBinding(),
        audit: emptyBinding(),
        access: emptyBinding(),
      },
    };
  }

  const operations = parseOpenApiDocument(doc);
  const findOp = (method: OpenApiOperation["method"], ...needles: string[]) =>
    operations.find(
      (op) =>
        op.method === method &&
        needles.some((n) => {
          const lp = op.path.toLowerCase();
          return lp === n || lp.endsWith(n);
        }),
    );

  const health = operations.find(
    (op) =>
      op.method === "GET" &&
      !hasPathParam(op.path) &&
      /\/(health|healthz|readyz|livez)(\/|$)/.test(op.path.toLowerCase()),
  );

  const environments = operations.find(
    (op) =>
      op.method === "GET" &&
      !hasPathParam(op.path) &&
      /\/environments(\/|$)/.test(op.path.toLowerCase()),
  );

  const securitySchemesObj = doc.components?.securitySchemes ?? {};
  const securitySchemeNames = Object.keys(securitySchemesObj);
  const usesCookies = Object.values(securitySchemesObj).some(
    (scheme) =>
      scheme &&
      typeof scheme === "object" &&
      String(scheme.in ?? "").toLowerCase() === "cookie",
  );
  const requiresAnyAuth =
    securitySchemeNames.length > 0 ||
    (Array.isArray(doc.security) && doc.security.length > 0) ||
    operations.some((op) => op.requiresAuth);

  const auth = {
    login: findOp("POST", "/auth/login", "/auth/token", "/login", "/token"),
    refresh: findOp("POST", "/auth/refresh", "/refresh"),
    logout: findOp("POST", "/auth/logout", "/logout"),
    me: findOp("GET", "/auth/me", "/users/me", "/me"),
    usesCookies,
    requiresAnyAuth,
    securitySchemes: securitySchemeNames.length > 0 ? securitySchemeNames : undefined,
  };

  const experiments = pickCollectionBinding(operations, "experiments", [
    "compare",
    "runs",
    "artifacts",
    "metrics",
  ]);
  const runs = pickCollectionBinding(operations, "runs", [
    "metrics",
    "parameters",
    "params",
    "artifacts",
    "compare",
  ]);
  const models = pickCollectionBinding(operations, "models", [
    "versions",
    "artifacts",
    "runs",
    "candidates",
    "releases",
    "lineage",
  ]);
  const candidates = pickCollectionBinding(operations, "candidates", [
    "verify",
    "gate",
    "gates",
    "evaluate",
    "evaluation",
    "evaluations",
    "report",
    "manifest",
    "status",
    "artifacts",
  ]);
  const artifacts = pickCollectionBinding(operations, "artifacts", ["download", "content", "metadata"]);
  const evaluations = pickCollectionBinding(operations, "evaluations", ["status", "report", "cancel"]);
  const jobs = pickCollectionBinding(operations, "jobs", ["status", "retry", "cancel", "logs", "history", "errors"]);
  const exportsBinding = pickCollectionBinding(operations, "exports", ["onnx", "download", "content", "status", "retry", "artifacts"]);
  const releases = pickCollectionBinding(operations, "releases", ["sign", "verify", "promote", "revoke", "rollback", "receipt", "export", "approve"]);
  const promotions = pickCollectionBinding(operations, "promotions", ["approve", "authorize", "history", "reject"]);
  const deployments = pickCollectionBinding(operations, "deployments", ["package", "packages", "start", "stop", "health", "rollback", "predict", "records"]);
  const rollbacks = pickCollectionBinding(operations, "rollbacks", ["execute", "authorize", "approve", "verify", "history"]);
  const predictions = pickCollectionBinding(operations, "predictions", ["predict", "infer"]);
  const monitoring = pickCollectionBinding(operations, "monitoring", ["metrics", "drift", "performance", "health"]);
  const alerts = pickCollectionBinding(operations, "alerts", ["acknowledge", "resolve", "dismiss"]);
  const audit = pickCollectionBinding(operations, "audit", ["logs", "events", "history", "export"]);
  if (!audit.list) {
    const auditLogs = pickCollectionBinding(operations, "audit-logs", ["events", "history"]);
    const auditLogsSnake = pickCollectionBinding(operations, "audit_logs", ["events", "history"]);
    const resolvedAudit = auditLogs.list || auditLogs.detail ? auditLogs : auditLogsSnake;
    if (resolvedAudit.list) audit.list = resolvedAudit.list;
    if (resolvedAudit.detail && !audit.detail) audit.detail = resolvedAudit.detail;
  }
  if (!exportsBinding.actions.onnx) {
    const onnxOp = operations.find(
      (op) =>
        (op.method === "POST" || op.method === "GET") &&
        /\/onnx(\/|$)/i.test(op.path),
    );
    if (onnxOp) {
      exportsBinding.actions.onnx = onnxOp;
      if (onnxOp.method === "GET" && !hasPathParam(onnxOp.path) && !exportsBinding.list) {
        exportsBinding.list = onnxOp;
      }
    }
  }
  if (!exportsBinding.actions.create && releases.actions.export) {
    exportsBinding.actions.create = releases.actions.export;
  }
  if (!jobs.list && evaluations.list) {
    jobs.list = evaluations.list;
  }
  if (!jobs.actions.retry) {
    const retryOp = operations.find(
      (op) => op.method === "POST" && /\/(jobs|tasks|evaluations)\/\{[^}]+\}\/retry\/?$/i.test(op.path),
    );
    if (retryOp) jobs.actions.retry = retryOp;
  }
  const access = pickCollectionBinding(operations, "users", ["roles", "permissions", "tokens"]);

  // Refine nested experiment runs / standalone runs / compare / artifact download / evaluation job polling
  if (!experiments.actions.runs) {
    const expRunsOp = operations.find(
      (op) =>
        op.method === "GET" &&
        /\/experiments\/\{[^}]+\}\/runs\/?$/i.test(op.path),
    );
    if (expRunsOp) experiments.actions.runs = expRunsOp;
  }
  if (!runs.detail) {
    const nestedRunDetail = operations.find(
      (op) =>
        op.method === "GET" &&
        /\/experiments\/\{[^}]+\}\/runs\/\{[^}]+\}\/?$/i.test(op.path),
    );
    if (nestedRunDetail) runs.detail = nestedRunDetail;
  }
  if (!runs.actions.compare && !experiments.actions.compare) {
    const compareOp = operations.find(
      (op) =>
        (op.method === "GET" || op.method === "POST") &&
        /\/(runs|experiments)\/(?:\{[^}]+\}\/)?compare/i.test(op.path),
    );
    if (compareOp) runs.actions.compare = compareOp;
  }
  if (!artifacts.actions.download) {
    const dlOp = operations.find(
      (op) =>
        op.method === "GET" &&
        /\/artifacts\/\{[^}]+\}(?:\/download|\/content)?\/?$/i.test(op.path),
    );
    if (dlOp) artifacts.actions.download = dlOp;
  }
  if (!evaluations.detail && jobs.detail) {
    evaluations.detail = jobs.detail;
  }
  if (!evaluations.actions.status && (jobs.actions.status || jobs.detail)) {
    evaluations.actions.status = jobs.actions.status ?? jobs.detail;
  }
  if (!candidates.actions.jobStatus) {
    const jobStatusOp =
      operations.find(
        (op) =>
          op.method === "GET" &&
          /\/(candidates\/\{[^}]+\}\/(?:evaluations?|jobs?)\/\{[^}]+\}|evaluations?\/\{[^}]+\}|jobs?\/\{[^}]+\})/i.test(
            op.path,
          ),
      ) ?? evaluations.actions.status ?? evaluations.detail;
    if (jobStatusOp) candidates.actions.jobStatus = jobStatusOp;
  }

  if (!monitoring.list) {
    monitoring.list = operations.find(
      (op) =>
        op.method === "GET" &&
        !hasPathParam(op.path) &&
        /\/(metrics|telemetry|drift)/.test(op.path.toLowerCase()),
    );
  }
  if (!monitoring.actions.drift) {
    const driftOp = operations.find(
      (op) => op.method === "GET" && op.path.toLowerCase().includes("/drift"),
    );
    if (driftOp) monitoring.actions.drift = driftOp;
  }
  if (!monitoring.actions.performance) {
    const perfOp = operations.find(
      (op) => op.method === "GET" && op.path.toLowerCase().includes("/performance"),
    );
    if (perfOp) monitoring.actions.performance = perfOp;
  }
  if (!predictions.actions.predict) {
    const predictOp = operations.find(
      (op) =>
        op.method === "POST" &&
        (/\/predict(\/|$)/.test(op.path.toLowerCase()) || /\/infer(\/|$)/.test(op.path.toLowerCase())),
    );
    if (predictOp) predictions.actions.predict = predictOp;
  }
  if (!rollbacks.list && !rollbacks.actions.execute) {
    const fallbackRollback = operations.find(
      (op) => op.path.toLowerCase().includes("/rollback"),
    );
    if (fallbackRollback) rollbacks.actions.rollback = fallbackRollback;
  }

  const checkSupported = (cond: boolean, missingDesc: string) =>
    cond
      ? { supported: true }
      : {
          supported: false,
          reason: `Not exposed in the connected backend OpenAPI specification (${missingDesc}).`,
        };

  return {
    specLoaded: true,
    apiTitle: doc.info?.title,
    apiVersion: doc.info?.version,
    operations,
    health,
    environments,
    auth,
    sections: {
      overview: { supported: true },
      experiments: checkSupported(
        Boolean(experiments.list || runs.list),
        "expected GET /experiments or GET /runs",
      ),
      models: checkSupported(Boolean(models.list), "expected GET /models"),
      candidates: checkSupported(Boolean(candidates.list), "expected GET /candidates"),
      releases: checkSupported(Boolean(releases.list), "expected GET /releases"),
      exports: checkSupported(
        Boolean(
          exportsBinding.list ||
            exportsBinding.actions.create ||
            exportsBinding.actions.onnx ||
            releases.actions.export,
        ),
        "expected /exports, /onnx, or /releases/{id}/export",
      ),
      deployments: checkSupported(Boolean(deployments.list), "expected GET /deployments"),
      rollbacks: checkSupported(
        Boolean(
          rollbacks.list ||
            rollbacks.actions.execute ||
            rollbacks.actions.rollback ||
            releases.actions.rollback ||
            deployments.actions.rollback,
        ),
        "expected /rollbacks, /releases/{id}/rollback, or /deployments/{id}/rollback",
      ),
      predictions: checkSupported(
        Boolean(predictions.list || predictions.actions.predict),
        "expected /predictions or POST /predict",
      ),
      monitoring: checkSupported(
        Boolean(monitoring.list || monitoring.actions.drift || monitoring.actions.performance),
        "expected /monitoring, /metrics, or /drift",
      ),
      alerts: checkSupported(Boolean(alerts.list), "expected GET /alerts"),
      jobs: checkSupported(
        Boolean(jobs.list || jobs.detail || evaluations.list || evaluations.detail),
        "expected /jobs or /evaluations endpoints",
      ),
      playground: checkSupported(
        Boolean(deployments.list && (predictions.actions.predict || deployments.actions.predict)),
        "expected /deployments and prediction endpoint",
      ),
      "api-docs": checkSupported(operations.length > 0, "OpenAPI paths empty"),
      access: checkSupported(
        Boolean(access.list || audit.list || auth.me || auth.login),
        "expected /auth/*, /users, or /audit endpoints",
      ),
      settings: { supported: true },
    },
    bindings: {
      experiments,
      runs,
      models,
      candidates,
      artifacts,
      evaluations,
      releases,
      exports: exportsBinding,
      promotions,
      deployments,
      rollbacks,
      predictions,
      monitoring,
      alerts,
      jobs,
      audit,
      access,
    },
  };
};

const encodeSafePathParam = (name: string, raw: string | number): string => {
  const str = String(raw);
  if (!str || str === "." || str === "..") {
    throw new Error(`Invalid value for path parameter "${name}".`);
  }
  return encodeURIComponent(str);
};

/**
 * Substitutes route parameters safely into an OpenAPI path template.
 * - Multi-parameter routes require exact named values for every placeholder (never falls back to reusing another parameter).
 * - Single-parameter routes allow a generic `{ id }` fallback when the exact parameter name is omitted.
 * - Throws if any placeholder is missing, empty, or a traversal segment ("." / "..").
 */
export const fillOperationPath = (
  pathTemplate: string,
  params: Record<string, string | number>,
): string => {
  const placeholders = Array.from(pathTemplate.matchAll(/\{([^}]+)\}/g)).map((m) => m[1]);
  const uniquePlaceholders = Array.from(new Set(placeholders));

  if (uniquePlaceholders.length === 0) {
    return pathTemplate;
  }

  const singlePlaceholder = uniquePlaceholders.length === 1;
  const resolvedValues = new Map<string, string>();
  const missing: string[] = [];

  for (const name of uniquePlaceholders) {
    let raw: string | number | undefined;
    if (Object.prototype.hasOwnProperty.call(params, name)) {
      raw = params[name];
    } else if (singlePlaceholder && Object.prototype.hasOwnProperty.call(params, "id")) {
      raw = params.id;
    }

    if (raw === undefined || raw === null || String(raw) === "") {
      missing.push(name);
      continue;
    }
    resolvedValues.set(name, encodeSafePathParam(name, raw));
  }

  if (missing.length > 0) {
    throw new Error(
      `Missing required path parameter(s) [${missing.join(", ")}] for route template ${pathTemplate}.`,
    );
  }

  const result = pathTemplate.replace(/\{([^}]+)\}/g, (_match, name: string) => {
    const val = resolvedValues.get(name);
    if (val === undefined) {
      throw new Error(`Unresolved path parameter "${name}" for route template ${pathTemplate}.`);
    }
    return val;
  });

  if (/\{[^}]+\}/.test(result)) {
    throw new Error(`Unresolved path placeholders remain in route template ${pathTemplate}.`);
  }

  return result;
};

export const SECTION_LABELS: Record<ConsoleSectionKey, string> = {
  overview: "Overview",
  experiments: "Experiments",
  models: "Models",
  candidates: "Candidates",
  releases: "Releases",
  exports: "Exports",
  deployments: "Deployments",
  rollbacks: "Rollbacks",
  predictions: "Predictions",
  monitoring: "Monitoring",
  alerts: "Alerts",
  jobs: "Jobs",
  playground: "Playground",
  "api-docs": "API Reference",
  access: "Team & Access",
  settings: "Settings",
};
