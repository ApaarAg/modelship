import type {
  CapabilityBinding,
  ConsoleSectionKey,
  DiscoveredCapabilities,
  OpenApiDocument,
  OpenApiOperation,
  OpenApiParameter,
} from "../types/console";

const HTTP_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"] as const;

const resolveRef = (
  node: unknown,
  schemas: Record<string, Record<string, unknown>> | undefined,
  seen = new Set<string>(),
): Record<string, unknown> | undefined => {
  if (!node || typeof node !== "object") return undefined;
  const obj = node as Record<string, unknown>;
  if (typeof obj.$ref === "string" && schemas) {
    const refName = obj.$ref.replace(/^#\/components\/schemas\//, "");
    if (seen.has(refName)) return { type: "object", title: refName };
    const target = schemas[refName];
    if (target) {
      seen.add(refName);
      return resolveRef(target, schemas, seen);
    }
  }

  if (obj.properties && typeof obj.properties === "object") {
    const resolvedProps: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(obj.properties as Record<string, unknown>)) {
      resolvedProps[k] = resolveRef(v, schemas, new Set(seen)) ?? v;
    }
    return { ...obj, properties: resolvedProps };
  }

  if (obj.items) {
    return { ...obj, items: resolveRef(obj.items, schemas, new Set(seen)) ?? obj.items };
  }

  return obj;
};

export const parseOpenApiDocument = (doc: OpenApiDocument | null | undefined): OpenApiOperation[] => {
  if (!doc || !doc.paths || typeof doc.paths !== "object") return [];
  const schemas = doc.components?.schemas;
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

      const security = op.security;
      const requiresAuth = Array.isArray(security) ? security.length > 0 : false;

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
  const matching = ops.filter((op) => op.path.toLowerCase().includes(`/${seg}`));

  const list = matching.find(
    (op) =>
      op.method === "GET" &&
      (op.path.toLowerCase().endsWith(`/${seg}`) || op.path.toLowerCase().endsWith(`/${seg}/`)),
  );

  const escapedSeg = seg.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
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
        deployments: unavailable,
        rollbacks: unavailable,
        predictions: unavailable,
        monitoring: unavailable,
        alerts: unavailable,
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
        promotions: emptyBinding(),
        deployments: emptyBinding(),
        rollbacks: emptyBinding(),
        predictions: emptyBinding(),
        monitoring: emptyBinding(),
        alerts: emptyBinding(),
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

  const auth = {
    login: findOp("POST", "/auth/login", "/auth/token", "/login", "/token"),
    refresh: findOp("POST", "/auth/refresh", "/refresh"),
    logout: findOp("POST", "/auth/logout", "/logout"),
    me: findOp("GET", "/auth/me", "/users/me", "/me"),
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
  const jobs = pickCollectionBinding(operations, "jobs", ["status"]);
  const releases = pickCollectionBinding(operations, "releases", ["sign", "verify", "promote", "revoke", "rollback", "receipt"]);
  const promotions = pickCollectionBinding(operations, "promotions", ["approve", "authorize", "history"]);
  const deployments = pickCollectionBinding(operations, "deployments", ["package", "packages", "start", "stop", "health", "rollback", "predict", "records"]);
  const rollbacks = pickCollectionBinding(operations, "rollbacks", ["execute", "verify", "history"]);
  const predictions = pickCollectionBinding(operations, "predictions", ["predict", "infer"]);
  const monitoring = pickCollectionBinding(operations, "monitoring", ["metrics", "drift", "performance", "health"]);
  const alerts = pickCollectionBinding(operations, "alerts", ["acknowledge", "resolve", "dismiss"]);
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
      playground: checkSupported(
        Boolean(deployments.list && (predictions.actions.predict || deployments.actions.predict)),
        "expected /deployments and prediction endpoint",
      ),
      "api-docs": checkSupported(operations.length > 0, "OpenAPI paths empty"),
      access: checkSupported(
        Boolean(access.list || auth.me || auth.login),
        "expected /auth/* or /users endpoints",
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
      promotions,
      deployments,
      rollbacks,
      predictions,
      monitoring,
      alerts,
      access,
    },
  };
};

export const fillOperationPath = (
  pathTemplate: string,
  params: Record<string, string | number>,
): string => {
  let result = pathTemplate;
  for (const [key, val] of Object.entries(params)) {
    result = result.replace(`{${key}}`, encodeURIComponent(String(val)));
  }
  const firstVal = Object.values(params)[0];
  if (firstVal !== undefined && /\{[^}]+\}/.test(result)) {
    result = result.replace(/\{[^}]+\}/, encodeURIComponent(String(firstVal)));
  }
  return result;
};

export const SECTION_LABELS: Record<ConsoleSectionKey, string> = {
  overview: "Overview",
  experiments: "Experiments",
  models: "Models",
  candidates: "Candidates",
  releases: "Releases",
  deployments: "Deployments",
  rollbacks: "Rollbacks",
  predictions: "Predictions",
  monitoring: "Monitoring",
  alerts: "Alerts",
  playground: "Playground",
  "api-docs": "API Reference",
  access: "Team & Access",
  settings: "Settings",
};
