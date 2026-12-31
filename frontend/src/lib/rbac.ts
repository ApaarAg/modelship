import type { AuthUser, ConsoleRole } from "../types/console";

export interface RolePermissions {
  role: ConsoleRole;
  canViewWorkspace: boolean;
  canRunPredictions: boolean;
  canOperateLifecycle: boolean;
  canApproveReleases: boolean;
  canManageAccess: boolean;
}

export const ROLE_RANK: Record<ConsoleRole, number> = {
  Viewer: 0,
  Operator: 1,
  Approver: 2,
  Admin: 3,
};

const NEGATION_TOKENS = new Set(["non", "not", "no"]);

const pickHigherRole = (a: ConsoleRole, b: ConsoleRole): ConsoleRole =>
  ROLE_RANK[b] > ROLE_RANK[a] ? b : a;

const normalizeRoleString = (raw: string): ConsoleRole => {
  const lower = raw.trim().toLowerCase();
  if (!lower) return "Viewer";
  const tokens = lower.split(/[\s:._/-]+/).filter(Boolean);
  if (tokens.some((t) => NEGATION_TOKENS.has(t))) {
    return "Viewer";
  }
  if (
    tokens.some((t) => t === "readonly") ||
    tokens.some((t, idx) => t === "read" && tokens[idx + 1] === "only")
  ) {
    return "Viewer";
  }

  if (tokens.some((t) => t === "admin" || t === "administrator" || t === "superadmin")) {
    return "Admin";
  }
  if (tokens.some((t) => t === "approver" || t === "approve")) {
    return "Approver";
  }
  if (
    tokens.some(
      (t) =>
        t === "operator" ||
        t === "operate" ||
        t === "engineer" ||
        t === "write" ||
        t === "writer" ||
        t === "editor" ||
        t === "maintainer",
    )
  ) {
    return "Operator";
  }
  return "Viewer";
};

/**
 * Returns true if the raw value contains at least one non-empty string role claim.
 */
export const hasExplicitRole = (raw?: unknown): boolean => {
  if (typeof raw === "string") return raw.trim().length > 0;
  if (Array.isArray(raw)) {
    return raw.some((item) => typeof item === "string" && item.trim().length > 0);
  }
  return false;
};

/**
 * Extracts raw role strings from string or string-array values, ignoring non-string entries.
 */
export const extractRoleStrings = (...sources: unknown[]): string[] => {
  const collected: string[] = [];
  for (const src of sources) {
    if (typeof src === "string") {
      const trimmed = src.trim();
      if (trimmed) collected.push(trimmed);
    } else if (Array.isArray(src)) {
      for (const item of src) {
        if (typeof item === "string") {
          const trimmed = item.trim();
          if (trimmed) collected.push(trimmed);
        }
      }
    }
  }
  return Array.from(new Set(collected));
};

/**
 * Normalizes a string or string-array role claim to the highest-ranked ConsoleRole.
 * Never downgrades a higher privilege when multiple roles are supplied.
 */
export const normalizeRole = (raw?: unknown): ConsoleRole => {
  if (typeof raw === "string") {
    return normalizeRoleString(raw);
  }
  if (Array.isArray(raw)) {
    let highest: ConsoleRole = "Viewer";
    for (const item of raw) {
      if (typeof item === "string") {
        highest = pickHigherRole(highest, normalizeRoleString(item));
      }
    }
    return highest;
  }
  return "Viewer";
};

/**
 * Resolves the highest-ranked ConsoleRole across one or more role sources.
 */
export const resolveHighestRole = (...sources: unknown[]): ConsoleRole => {
  let highest: ConsoleRole = "Viewer";
  for (const src of sources) {
    highest = pickHigherRole(highest, normalizeRole(src));
  }
  return highest;
};

export const getRolePermissions = (user: AuthUser | null): RolePermissions => {
  if (!user) {
    return {
      role: "Viewer",
      canViewWorkspace: true,
      canRunPredictions: false,
      canOperateLifecycle: false,
      canApproveReleases: false,
      canManageAccess: false,
    };
  }

  const role = resolveHighestRole(user.role, user.roles);
  return {
    role,
    canViewWorkspace: true,
    canRunPredictions: role === "Operator" || role === "Approver" || role === "Admin",
    canOperateLifecycle: role === "Operator" || role === "Approver" || role === "Admin",
    canApproveReleases: role === "Approver" || role === "Admin",
    canManageAccess: role === "Admin",
  };
};
