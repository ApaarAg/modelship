import type { AuthUser, ConsoleRole } from "../types/console";

export interface RolePermissions {
  role: ConsoleRole;
  canViewWorkspace: boolean;
  canRunPredictions: boolean;
  canOperateLifecycle: boolean;
  canApproveReleases: boolean;
  canManageAccess: boolean;
}

export const normalizeRole = (raw?: unknown): ConsoleRole => {
  if (typeof raw !== "string") return "Viewer";
  const lower = raw.trim().toLowerCase();
  if (lower.includes("admin")) return "Admin";
  if (lower.includes("approv")) return "Approver";
  if (lower.includes("operat") || lower.includes("engineer") || lower.includes("write")) {
    return "Operator";
  }
  return "Viewer";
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

  const role = normalizeRole(user.role);
  return {
    role,
    canViewWorkspace: true,
    canRunPredictions: role === "Operator" || role === "Approver" || role === "Admin",
    canOperateLifecycle: role === "Operator" || role === "Approver" || role === "Admin",
    canApproveReleases: role === "Approver" || role === "Admin",
    canManageAccess: role === "Admin" || role === "Approver",
  };
};
