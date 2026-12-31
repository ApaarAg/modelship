export type ConsoleRole = "Viewer" | "Operator" | "Approver" | "Admin";

export type AuthLifecycleStatus = "unauthenticated" | "authenticated" | "expired" | "revoked";

export type ConsoleSectionKey =
  | "overview"
  | "experiments"
  | "models"
  | "candidates"
  | "releases"
  | "exports"
  | "deployments"
  | "rollbacks"
  | "predictions"
  | "monitoring"
  | "alerts"
  | "jobs"
  | "playground"
  | "api-docs"
  | "access"
  | "settings";

export type ApiConnectionStatus =
  | "unconfigured"
  | "checking"
  | "connected"
  | "degraded"
  | "unreachable";

export interface OpenApiParameter {
  name: string;
  in: "path" | "query" | "header" | "cookie";
  required?: boolean;
  description?: string;
  schema?: Record<string, unknown>;
}

export interface OpenApiOperation {
  id: string;
  path: string;
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  operationId?: string;
  summary?: string;
  description?: string;
  tags: string[];
  parameters: OpenApiParameter[];
  requestBodySchema?: Record<string, unknown>;
  requestBodyContentType?: string;
  requestBodyRequired?: boolean;
  requiresAuth: boolean;
  responses: Record<string, { description?: string; schema?: Record<string, unknown> }>;
}

export interface OpenApiDocument {
  openapi?: string;
  info?: {
    title?: string;
    version?: string;
    description?: string;
  };
  servers?: Array<{ url: string; description?: string }>;
  security?: Array<Record<string, string[]>>;
  paths?: Record<string, Record<string, Record<string, unknown>>>;
  components?: {
    schemas?: Record<string, Record<string, unknown>>;
    securitySchemes?: Record<string, Record<string, unknown>>;
  };
}

export interface CapabilityBinding {
  list?: OpenApiOperation;
  detail?: OpenApiOperation;
  actions: Record<string, OpenApiOperation>;
}

export interface DiscoveredCapabilities {
  specLoaded: boolean;
  apiTitle?: string;
  apiVersion?: string;
  operations: OpenApiOperation[];
  health?: OpenApiOperation;
  environments?: OpenApiOperation;
  auth: {
    login?: OpenApiOperation;
    refresh?: OpenApiOperation;
    logout?: OpenApiOperation;
    me?: OpenApiOperation;
    usesCookies?: boolean;
    requiresAnyAuth?: boolean;
    securitySchemes?: string[];
  };
  sections: Record<ConsoleSectionKey, { supported: boolean; reason?: string }>;
  bindings: {
    experiments: CapabilityBinding;
    runs: CapabilityBinding;
    models: CapabilityBinding;
    candidates: CapabilityBinding;
    artifacts: CapabilityBinding;
    evaluations: CapabilityBinding;
    releases: CapabilityBinding;
    exports: CapabilityBinding;
    promotions: CapabilityBinding;
    deployments: CapabilityBinding;
    rollbacks: CapabilityBinding;
    predictions: CapabilityBinding;
    monitoring: CapabilityBinding;
    alerts: CapabilityBinding;
    jobs: CapabilityBinding;
    audit: CapabilityBinding;
    access: CapabilityBinding;
  };
}

export interface AuthUser {
  id: string;
  email?: string;
  username?: string;
  name?: string;
  role: ConsoleRole;
  roles?: string[];
  permissions?: string[];
}

export interface AuthSession {
  accessToken: string;
  refreshToken?: string;
  tokenType?: string;
  expiresAt?: number;
  cookieMode?: boolean;
  user: AuthUser | null;
}

export interface HealthProbeResult {
  status: ApiConnectionStatus;
  httpStatus?: number;
  latencyMs?: number;
  checkedAt: string;
  message: string;
  payload?: Record<string, unknown>;
}

export interface GenericRecord {
  [key: string]: unknown;
}
