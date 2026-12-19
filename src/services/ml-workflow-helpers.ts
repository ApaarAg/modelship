import type { GenericRecord, OpenApiOperation } from "../types/console";

export interface ArtifactViewItem {
  id: string;
  name: string;
  type: string;
  sizeBytes?: number;
  sizeLabel: string;
  sha256?: string;
  opaqueRef?: string;
  downloadable: boolean;
  raw: GenericRecord;
}

export interface ComparisonMetricRow {
  metric: string;
  values: Record<string, number | undefined>;
  min?: number;
  max?: number;
}

export interface ComparisonParamRow {
  parameter: string;
  values: Record<string, string>;
  differs: boolean;
}

export interface GateCheckItem {
  name: string;
  decision: "PASS" | "FAIL" | "INCOMPLETE";
  rawStatus: string;
  measured?: string;
  threshold?: string;
  operator?: string;
  reason?: string;
}

export interface VerificationCheckItem {
  name: string;
  status: "PASS" | "FAIL" | "PENDING";
  rawStatus: string;
  detail?: string;
}

export type EvaluationJobState = "idle" | "queued" | "running" | "completed" | "failed";

/**
 * Checks whether an OpenAPI operation declares support for a given parameter name.
 */
export const supportsQueryParam = (
  op: OpenApiOperation | undefined,
  ...paramNames: string[]
): string | undefined => {
  if (!op) return undefined;
  for (const name of paramNames) {
    const hit = op.parameters.find(
      (p) => p.in === "query" && p.name.toLowerCase() === name.toLowerCase(),
    );
    if (hit) return hit.name;
  }
  return undefined;
};

/**
 * Formats byte sizes cleanly without inventing zero when unknown.
 */
export const formatBytes = (raw: unknown): string => {
  const num = typeof raw === "number" ? raw : typeof raw === "string" && raw.trim() ? Number(raw) : NaN;
  if (!Number.isFinite(num) || num < 0) return "—";
  if (num < 1024) return `${Math.round(num)} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = num / 1024;
  let unitIdx = 0;
  while (value >= 1024 && unitIdx < units.length - 1) {
    value /= 1024;
    unitIdx += 1;
  }
  return `${value.toFixed(value >= 10 ? 1 : 2)} ${units[unitIdx]}`;
};

const FILESYSTEM_PATH_RE =
  /^(?:[a-zA-Z]:\\|\\\\|file:\/\/|\/(?:home|Users|var|tmp|opt|srv|etc|mnt|data|app|root|usr)\b)/i;

/**
 * Strips raw filesystem / internal storage locations so Console UI never exposes host paths.
 * Keeps safe basename / opaque identifier for display and API download dispatch.
 */
export const sanitizeOpaqueReference = (raw: unknown): string | undefined => {
  if (typeof raw !== "string") return undefined;
  const trimmed = raw.trim();
  if (!trimmed) return undefined;
  if (FILESYSTEM_PATH_RE.test(trimmed)) {
    return undefined;
  }
  // If string contains multiple path segments starting with '/', strip directory prefix
  if (/^\/[^/]+\//.test(trimmed)) {
    return undefined;
  }
  return trimmed;
};

const extractSafeFilename = (raw: unknown): string | undefined => {
  if (typeof raw !== "string") return undefined;
  const trimmed = raw.trim();
  if (!trimmed) return undefined;
  const parts = trimmed.split(/[\\/]/).filter(Boolean);
  return parts.length > 0 ? parts[parts.length - 1] : undefined;
};

export const normalizeArtifacts = (
  rawList: unknown,
  hasDownloadEndpoint: boolean,
): ArtifactViewItem[] => {
  if (!Array.isArray(rawList)) return [];
  return rawList
    .filter((entry): entry is GenericRecord => Boolean(entry && typeof entry === "object"))
    .map((entry, idx) => {
      const id = String(entry.id ?? entry.artifact_id ?? entry.digest ?? `artifact-${idx + 1}`);
      const rawName =
        entry.name ??
        entry.filename ??
        extractSafeFilename(entry.path) ??
        extractSafeFilename(entry.uri) ??
        extractSafeFilename(entry.artifact_uri) ??
        id;
      const type = String(entry.type ?? entry.media_type ?? entry.content_type ?? entry.format ?? "artifact");
      const rawSize = entry.size_bytes ?? entry.size ?? entry.bytes;
      const sizeBytes =
        typeof rawSize === "number" && Number.isFinite(rawSize)
          ? rawSize
          : typeof rawSize === "string" && Number.isFinite(Number(rawSize))
            ? Number(rawSize)
            : undefined;
      const sha256 =
        typeof entry.sha256 === "string"
          ? entry.sha256
          : typeof entry.checksum === "string"
            ? entry.checksum
            : undefined;
      const opaqueRef = sanitizeOpaqueReference(entry.artifact_id ?? entry.id ?? entry.uri);

      const hasActionUrl =
        typeof entry.download_url === "string" && /^https?:\/\//i.test(entry.download_url);

      return {
        id,
        name: String(rawName),
        type,
        sizeBytes,
        sizeLabel: formatBytes(sizeBytes),
        sha256,
        opaqueRef,
        downloadable: Boolean(hasActionUrl || (hasDownloadEndpoint && (entry.id || entry.artifact_id))),
        raw: entry,
      };
    });
};

/**
 * Extracts scalar numeric metrics cleanly from nested or flat run metric payloads.
 */
export const extractNumericMetrics = (raw: unknown): Record<string, number> => {
  if (!raw || typeof raw !== "object") return {};
  const result: Record<string, number> = {};
  const walk = (obj: Record<string, unknown>, prefix = "") => {
    for (const [k, v] of Object.entries(obj)) {
      const fullKey = prefix ? `${prefix}.${k}` : k;
      if (typeof v === "number" && Number.isFinite(v)) {
        result[fullKey] = v;
      } else if (v && typeof v === "object" && !Array.isArray(v)) {
        walk(v as Record<string, unknown>, fullKey);
      }
    }
  };
  walk(raw as Record<string, unknown>);
  return result;
};

/**
 * Extracts optional time-series history rows (e.g. epoch/step loss curves) if supplied by backend.
 */
export const extractMetricSeries = (
  run: GenericRecord | null | undefined,
): Array<Record<string, number | string>> => {
  if (!run) return [];
  const candidate =
    run.metric_history ?? run.history ?? run.series ?? run.telemetry ?? run.steps;
  if (!Array.isArray(candidate)) return [];
  return candidate
    .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === "object"))
    .map((item, idx) => {
      const point: Record<string, number | string> = {
        step:
          typeof item.step === "number" || typeof item.step === "string"
            ? item.step
            : typeof item.epoch === "number" || typeof item.epoch === "string"
              ? item.epoch
              : idx + 1,
      };
      for (const [k, v] of Object.entries(item)) {
        if (k === "step" || k === "epoch") continue;
        if (typeof v === "number" && Number.isFinite(v)) {
          point[k] = v;
        }
      }
      return point;
    })
    .filter((pt) => Object.keys(pt).length > 1);
};

export const flattenParameters = (raw: unknown): Record<string, string> => {
  if (!raw || typeof raw !== "object") return {};
  const out: Record<string, string> = {};
  const walk = (obj: Record<string, unknown>, prefix = "") => {
    for (const [k, v] of Object.entries(obj)) {
      const key = prefix ? `${prefix}.${k}` : k;
      if (v === null || v === undefined) {
        out[key] = "—";
      } else if (typeof v === "object" && !Array.isArray(v)) {
        walk(v as Record<string, unknown>, key);
      } else if (Array.isArray(v)) {
        out[key] = JSON.stringify(v);
      } else {
        out[key] = String(v);
      }
    }
  };
  walk(raw as Record<string, unknown>);
  return out;
};

/**
 * Returns true for evaluation metrics where lower numeric values indicate better performance.
 */
export const isLowerBetterMetric = (metricName: string): boolean => {
  const leaf = metricName.toLowerCase().split(".").pop() ?? metricName.toLowerCase();
  const tokens = leaf.split(/[\s_-]+/).filter(Boolean);
  return tokens.some((t) =>
    [
      "loss",
      "error",
      "err",
      "mae",
      "mse",
      "rmse",
      "mape",
      "smape",
      "logloss",
      "perplexity",
      "latency",
      "duration",
      "fpr",
      "fnr",
      "drift",
      "psi",
      "brier",
      "wer",
      "cer",
    ].includes(t),
  );
};

/**
 * Compares multiple runs cleanly:
 * - Never substitutes 0 for missing metrics (uses undefined so charts skip missing bars/lines cleanly).
 * - Flags configuration parameter differences accurately across selected runs.
 */
export const computeRunComparison = (
  runs: GenericRecord[],
): {
  runIds: string[];
  metricRows: ComparisonMetricRow[];
  parameterRows: ComparisonParamRow[];
} => {
  const runIds = runs.map((r, i) => String(r.run_id ?? r.id ?? `run-${i + 1}`));
  const metricSet = new Set<string>();
  const paramSet = new Set<string>();

  const perRunMetrics: Record<string, Record<string, number>> = {};
  const perRunParams: Record<string, Record<string, string>> = {};

  runs.forEach((run, i) => {
    const id = runIds[i];
    const m = {
      ...extractNumericMetrics(run.metrics),
      ...extractNumericMetrics(run.training_metrics ?? run.train_metrics),
      ...extractNumericMetrics(run.validation_metrics ?? run.val_metrics ?? run.eval_metrics),
    };
    const p = flattenParameters(run.parameters ?? run.params ?? run.hyperparameters ?? run.config);
    perRunMetrics[id] = m;
    perRunParams[id] = p;
    Object.keys(m).forEach((k) => metricSet.add(k));
    Object.keys(p).forEach((k) => paramSet.add(k));
  });

  const metricRows: ComparisonMetricRow[] = Array.from(metricSet)
    .sort()
    .map((metric) => {
      const values: Record<string, number | undefined> = {};
      const present: number[] = [];
      for (const id of runIds) {
        const val = perRunMetrics[id]?.[metric];
        values[id] = typeof val === "number" && Number.isFinite(val) ? val : undefined;
        if (values[id] !== undefined) present.push(values[id]!);
      }
      return {
        metric,
        values,
        min: present.length > 0 ? Math.min(...present) : undefined,
        max: present.length > 0 ? Math.max(...present) : undefined,
      };
    });

  const parameterRows: ComparisonParamRow[] = Array.from(paramSet)
    .sort()
    .map((parameter) => {
      const values: Record<string, string> = {};
      const distinct = new Set<string>();
      for (const id of runIds) {
        const val = perRunParams[id]?.[parameter] ?? "—";
        values[id] = val;
        distinct.add(val);
      }
      return {
        parameter,
        values,
        differs: distinct.size > 1,
      };
    });

  return { runIds, metricRows, parameterRows };
};

/**
 * Strictly maps backend quality-gate result values without ever inventing PASS.
 */
export const deriveGateDecision = (rawStatus: unknown): "PASS" | "FAIL" | "INCOMPLETE" => {
  if (rawStatus === true) return "PASS";
  if (rawStatus === false) return "FAIL";
  if (typeof rawStatus !== "string") return "INCOMPLETE";
  const norm = rawStatus.trim().toLowerCase();
  if (["pass", "passed", "succeeded", "success", "verified", "approved"].includes(norm)) {
    return "PASS";
  }
  if (["fail", "failed", "rejected", "breach", "error"].includes(norm)) {
    return "FAIL";
  }
  return "INCOMPLETE";
};

export const mapCandidateStatusDisplay = (
  raw: unknown,
): { label: string; raw: string; tone: "pass" | "fail" | "pending" | "neutral" } => {
  const rawStr = typeof raw === "string" && raw.trim() ? raw.trim() : typeof raw === "boolean" ? String(raw) : "—";
  const norm = rawStr.toLowerCase();
  if (raw === true || ["pass", "passed", "verified", "valid", "succeeded", "completed", "ready"].includes(norm)) {
    return { label: norm === "verified" ? "Verified" : "Passed", raw: rawStr, tone: "pass" };
  }
  if (raw === false || ["fail", "failed", "rejected", "invalid", "breach", "error"].includes(norm)) {
    return { label: norm === "rejected" ? "Rejected" : "Failed", raw: rawStr, tone: "fail" };
  }
  if (["queued", "running", "in_progress", "pending", "awaiting", "evaluating"].includes(norm)) {
    return {
      label: norm === "in_progress" ? "Running" : norm.charAt(0).toUpperCase() + norm.slice(1),
      raw: rawStr,
      tone: "pending",
    };
  }
  if (["incomplete", "partial", "skipped", "unverified", "not_run"].includes(norm)) {
    return {
      label: norm === "not_run" ? "Not Run" : norm.charAt(0).toUpperCase() + norm.slice(1),
      raw: rawStr,
      tone: "pending",
    };
  }
  return { label: rawStr, raw: rawStr, tone: "neutral" };
};

export const normalizeEvaluationJobState = (raw: unknown): EvaluationJobState => {
  if (typeof raw !== "string") return "idle";
  const norm = raw.trim().toLowerCase();
  if (["queued", "pending", "submitted"].includes(norm)) return "queued";
  if (["running", "in_progress", "processing", "evaluating"].includes(norm)) return "running";
  if (["completed", "succeeded", "finished", "pass", "passed", "fail", "failed", "done"].includes(norm)) {
    return norm === "failed" || norm === "fail" ? "failed" : "completed";
  }
  if (["error", "aborted", "cancelled", "timed_out"].includes(norm)) return "failed";
  return "idle";
};

export const isEvaluationTerminalStatus = (state: EvaluationJobState): boolean =>
  state === "completed" || state === "failed";

export const extractVerificationChecklist = (
  candidate: GenericRecord | null | undefined,
): VerificationCheckItem[] => {
  if (!candidate) return [];
  const rawChecks =
    candidate.verification_checks ??
    candidate.checks ??
    (candidate.artifact_verification as GenericRecord | undefined)?.checks;

  if (Array.isArray(rawChecks)) {
    return rawChecks
      .filter((c): c is GenericRecord => Boolean(c && typeof c === "object"))
      .map((c, idx) => {
        const rawStatus = String(c.status ?? (c.passed === true ? "passed" : c.passed === false ? "failed" : "pending"));
        const mapped = mapCandidateStatusDisplay(c.passed ?? rawStatus);
        return {
          name: String(c.name ?? c.check ?? `Check ${idx + 1}`),
          status: mapped.tone === "pass" ? "PASS" : mapped.tone === "fail" ? "FAIL" : "PENDING",
          rawStatus,
          detail: typeof c.message === "string" ? c.message : typeof c.reason === "string" ? c.reason : undefined,
        };
      });
  }

  // Extract structured integrity check if present without fabricating checks
  const items: VerificationCheckItem[] = [];
  const sha = candidate.sha256 ?? candidate.artifact_sha256 ?? candidate.checksum;
  const integrity = candidate.artifact_integrity_status ?? candidate.integrity_status ?? candidate.verification_status;
  if (sha !== undefined || integrity !== undefined) {
    const mapped = mapCandidateStatusDisplay(integrity ?? "pending");
    items.push({
      name: "Artifact Integrity & Digest Verification",
      status: mapped.tone === "pass" ? "PASS" : mapped.tone === "fail" ? "FAIL" : "PENDING",
      rawStatus: mapped.raw,
      detail: typeof sha === "string" ? `SHA-256: ${sha}` : undefined,
    });
  }
  return items;
};

export const extractGateResults = (
  candidate: GenericRecord | null | undefined,
): GateCheckItem[] => {
  if (!candidate) return [];
  const report = (candidate.evaluation_report as GenericRecord | undefined) ?? undefined;
  const rawList =
    candidate.quality_gate_results ??
    candidate.gate_results ??
    candidate.gates ??
    report?.gates ??
    report?.results;

  if (Array.isArray(rawList)) {
    return rawList
      .filter((g): g is GenericRecord => Boolean(g && typeof g === "object"))
      .map((g, idx) => {
        const rawStatus = String(g.status ?? g.decision ?? (g.passed === true ? "PASS" : g.passed === false ? "FAIL" : "INCOMPLETE"));
        return {
          name: String(g.name ?? g.gate ?? g.metric ?? `Gate ${idx + 1}`),
          decision: deriveGateDecision(g.decision ?? g.passed ?? g.status),
          rawStatus,
          measured: g.measured !== undefined ? String(g.measured) : g.actual !== undefined ? String(g.actual) : g.value !== undefined ? String(g.value) : undefined,
          threshold: g.threshold !== undefined ? String(g.threshold) : g.target !== undefined ? String(g.target) : undefined,
          operator: typeof g.operator === "string" ? g.operator : undefined,
          reason: typeof g.reason === "string" ? g.reason : typeof g.message === "string" ? g.message : undefined,
        };
      });
  }

  if (rawList && typeof rawList === "object") {
    return Object.entries(rawList as GenericRecord).map(([name, val]) => {
      if (val && typeof val === "object") {
        const g = val as GenericRecord;
        const rawStatus = String(g.status ?? g.decision ?? (g.passed === true ? "PASS" : g.passed === false ? "FAIL" : "INCOMPLETE"));
        return {
          name,
          decision: deriveGateDecision(g.decision ?? g.passed ?? g.status),
          rawStatus,
          measured: g.measured !== undefined ? String(g.measured) : g.actual !== undefined ? String(g.actual) : g.value !== undefined ? String(g.value) : undefined,
          threshold: g.threshold !== undefined ? String(g.threshold) : g.target !== undefined ? String(g.target) : undefined,
          operator: typeof g.operator === "string" ? g.operator : undefined,
          reason: typeof g.reason === "string" ? g.reason : typeof g.message === "string" ? g.message : undefined,
        };
      }
      return {
        name,
        decision: deriveGateDecision(val),
        rawStatus: String(val),
      };
    });
  }

  return [];
};

export const sortRecords = <T extends GenericRecord>(
  rows: T[],
  sortKey: string,
  direction: "asc" | "desc",
  getValue: (row: T, key: string) => string | number | undefined,
): T[] => {
  const copy = [...rows];
  copy.sort((a, b) => {
    const av = getValue(a, sortKey);
    const bv = getValue(b, sortKey);
    if (av === undefined && bv === undefined) return 0;
    if (av === undefined) return 1;
    if (bv === undefined) return -1;
    const cmp =
      typeof av === "number" && typeof bv === "number"
        ? av - bv
        : String(av).localeCompare(String(bv), undefined, { numeric: true });
    return direction === "asc" ? cmp : -cmp;
  });
  return copy;
};

export const paginateRecords = <T>(
  rows: T[],
  page: number,
  pageSize: number,
): { pageRows: T[]; totalPages: number; currentPage: number } => {
  const safeSize = Math.max(1, pageSize);
  const totalPages = Math.max(1, Math.ceil(rows.length / safeSize));
  const currentPage = Math.min(Math.max(1, page), totalPages);
  const start = (currentPage - 1) * safeSize;
  return {
    pageRows: rows.slice(start, start + safeSize),
    totalPages,
    currentPage,
  };
};
