const STORAGE_KEY_API_URL = "modelship.console.apiBaseUrl";
const STORAGE_KEY_HEALTH_PATH = "modelship.console.healthPath";
const STORAGE_KEY_OPENAPI_PATH = "modelship.console.openApiPath";

export interface ApiRuntimeConfig {
  baseUrl: string;
  openApiPath: string;
  healthPath: string;
  source: "env" | "storage" | "unconfigured";
}

export const validateHttpBaseUrl = (
  raw: string,
): { valid: boolean; normalized: string; error?: string } => {
  const trimmed = raw.trim().replace(/\/+$/, "");
  if (!trimmed) {
    return { valid: true, normalized: "" };
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return {
        valid: false,
        normalized: "",
        error: `Unsupported URL protocol "${parsed.protocol}". Use http:// or https://.`,
      };
    }
    if (!parsed.hostname) {
      return { valid: false, normalized: "", error: "API Base URL must include a valid hostname." };
    }
    return { valid: true, normalized: trimmed };
  } catch {
    return { valid: false, normalized: "", error: "Enter a valid http:// or https:// API Base URL." };
  }
};

export const normalizeBaseUrl = (raw: string): string => {
  const result = validateHttpBaseUrl(raw);
  return result.valid ? result.normalized : "";
};

export const normalizeRoutePath = (raw: string, fallback: string): string => {
  const trimmed = raw.trim();
  if (!trimmed) return fallback;
  return trimmed.startsWith("/") ? trimmed : `/${trimmed}`;
};

export const getDefaultEnvApiUrl = (): string => {
  const envVal = (import.meta.env?.VITE_MODELSHIP_API_URL as string | undefined) ?? "";
  return normalizeBaseUrl(envVal);
};

export const loadApiConfig = (): ApiRuntimeConfig => {
  const envUrl = getDefaultEnvApiUrl();
  if (typeof window === "undefined") {
    return {
      baseUrl: envUrl,
      openApiPath: "/openapi.json",
      healthPath: "/health",
      source: envUrl ? "env" : "unconfigured",
    };
  }

  try {
    const storedUrl = normalizeBaseUrl(window.localStorage.getItem(STORAGE_KEY_API_URL) ?? "");
    const openApiPath = normalizeRoutePath(
      window.localStorage.getItem(STORAGE_KEY_OPENAPI_PATH) ?? "",
      "/openapi.json",
    );
    const healthPath = normalizeRoutePath(
      window.localStorage.getItem(STORAGE_KEY_HEALTH_PATH) ?? "",
      "/health",
    );

    if (storedUrl) {
      return { baseUrl: storedUrl, openApiPath, healthPath, source: "storage" };
    }
    if (envUrl) {
      return { baseUrl: envUrl, openApiPath, healthPath, source: "env" };
    }
    return { baseUrl: "", openApiPath, healthPath, source: "unconfigured" };
  } catch {
    return {
      baseUrl: envUrl,
      openApiPath: "/openapi.json",
      healthPath: "/health",
      source: envUrl ? "env" : "unconfigured",
    };
  }
};

export const saveApiConfig = (config: {
  baseUrl: string;
  openApiPath?: string;
  healthPath?: string;
}): ApiRuntimeConfig => {
  const cleanUrl = normalizeBaseUrl(config.baseUrl);
  const cleanOpenApi = normalizeRoutePath(config.openApiPath ?? "", "/openapi.json");
  const cleanHealth = normalizeRoutePath(config.healthPath ?? "", "/health");

  if (typeof window !== "undefined") {
    try {
      if (cleanUrl) {
        window.localStorage.setItem(STORAGE_KEY_API_URL, cleanUrl);
      } else {
        window.localStorage.removeItem(STORAGE_KEY_API_URL);
      }
      window.localStorage.setItem(STORAGE_KEY_OPENAPI_PATH, cleanOpenApi);
      window.localStorage.setItem(STORAGE_KEY_HEALTH_PATH, cleanHealth);
    } catch {
      // Ignore storage quota / privacy mode errors cleanly
    }
  }

  return loadApiConfig();
};

export const clearStoredApiConfig = (): ApiRuntimeConfig => {
  if (typeof window !== "undefined") {
    try {
      window.localStorage.removeItem(STORAGE_KEY_API_URL);
      window.localStorage.removeItem(STORAGE_KEY_OPENAPI_PATH);
      window.localStorage.removeItem(STORAGE_KEY_HEALTH_PATH);
    } catch {
      // Ignore storage errors
    }
  }
  return loadApiConfig();
};
