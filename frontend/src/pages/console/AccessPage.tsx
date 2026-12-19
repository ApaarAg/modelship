/* eslint-disable */
import { useState } from "react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import { formatTimestamp, readField, useBackendCollection } from "@/hooks/useBackendCollection";
import {
  ApiErrorBanner,
  ConsoleDataTable,
  EndpointGapState,
  PageHeader,
  StatusBadge,
  TableSkeleton,
} from "@/components/console/console-ui";
import { AuthModal } from "@/components/console/AuthModal";
import type { ConsoleRole } from "@/types/console";

const ROLE_MATRIX: Array<{
  role: ConsoleRole;
  capabilities: string[];
}> = [
  {
    role: "Viewer",
    capabilities: [
      "Inspect workspace overview, experiments, models, candidates, releases, deployments, monitoring, and alerts",
      "Read OpenAPI documentation and inspect artifact manifests",
    ],
  },
  {
    role: "Operator",
    capabilities: [
      "All Viewer permissions",
      "Invoke candidate verification / quality gates and run predictions in Model Playground",
      "Create deployment packages and start or stop deployments",
      "Acknowledge or resolve operational alerts",
    ],
  },
  {
    role: "Approver",
    capabilities: [
      "All Operator permissions",
      "Create, sign, promote, and revoke immutable releases",
      "Authorize or execute production rollbacks",
    ],
  },
  {
    role: "Admin",
    capabilities: [
      "All Approver permissions",
      "Manage workspace RBAC assignments, users, and access policies",
    ],
  },
];

export const AccessPage = () => {
  const { config, capabilities, session, permissions, logoutSession } = useConsoleEnvironment();
  const [authOpen, setAuthOpen] = useState(false);

  const usersOp = capabilities.bindings.access.list;
  const auditOp = capabilities.bindings.audit.list;
  const usersQuery = useBackendCollection("users", usersOp);
  const auditQuery = useBackendCollection("audit-logs", auditOp);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Access Management"
        description="Inspect current session identity, role-based access enforcement, and Control Plane user accounts when exposed by the API."
        actions={
          session ? (
            <button
              type="button"
              onClick={() => logoutSession()}
              className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-white/25 px-4 font-geist text-[13px] font-medium text-white hover:border-white/60 whitespace-nowrap"
            >
              Sign Out
            </button>
          ) : (
            <button
              type="button"
              disabled={!capabilities.auth.login}
              onClick={() => setAuthOpen(true)}
              className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-[#d9d9d9] bg-[#d9d9d9] px-4 font-geist text-[13px] font-medium text-[#232323] hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-45 whitespace-nowrap"
            >
              Sign In
            </button>
          )
        }
      />

      <div className="grid grid-cols-1 gap-6 desktop-sm:grid-cols-2">
        {/* Session Summary */}
        <div className="console-panel border border-solid border-white/16 p-5 ipad:p-6">
          <h2 className="font-gemunu text-[22px] font-medium text-white">Active Session</h2>
          <dl className="mt-4 divide-y divide-white/10 font-geist text-[13px]">
            <div className="flex items-center justify-between py-2.5">
              <dt className="text-white/55">Authentication State</dt>
              <dd>
                <StatusBadge value={session ? "Authenticated" : "Unauthenticated"} />
              </dd>
            </div>
            <div className="flex items-center justify-between py-2.5">
              <dt className="text-white/55">Account</dt>
              <dd className="font-geist-mono text-white/90">
                {session?.user?.email ?? session?.user?.username ?? "—"}
              </dd>
            </div>
            <div className="flex items-center justify-between py-2.5">
              <dt className="text-white/55">Assigned Role</dt>
              <dd className="font-geist-mono text-white/90">
                {session ? permissions.role : "None (read-only UI)"}
              </dd>
            </div>
            <div className="flex items-center justify-between py-2.5">
              <dt className="text-white/55">Refresh Rotation Endpoint</dt>
              <dd className="font-geist-mono text-[12px] text-white/75">
                {capabilities.auth.refresh?.path ?? "Not exposed"}
              </dd>
            </div>
          </dl>
          <p className="mt-4 font-geist text-[12px] leading-[18px] text-white/50">
            UI permission gates hide unavailable controls for clarity; authoritative RBAC checks
            always execute server-side on the Control Plane API.
          </p>
        </div>

        {/* Role Capability Matrix */}
        <div className="console-panel border border-solid border-white/16 p-5 ipad:p-6">
          <h2 className="font-gemunu text-[22px] font-medium text-white">RBAC Role Hierarchy</h2>
          <div className="mt-4 space-y-4">
            {ROLE_MATRIX.map((item) => {
              const isCurrent = session && permissions.role === item.role;
              return (
                <div
                  key={item.role}
                  className={`border border-solid p-3.5 ${
                    isCurrent
                      ? "border-white/45 bg-white/[0.04]"
                      : "border-white/12 bg-[#161616]"
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-geist text-[13.5px] font-semibold text-white">
                      {item.role}
                    </span>
                    {isCurrent && <StatusBadge value="Current Role" />}
                  </div>
                  <ul className="mt-2 space-y-1">
                    {item.capabilities.map((cap) => (
                      <li key={cap} className="font-geist text-[12px] leading-[18px] text-white/65">
                        · {cap}
                      </li>
                    ))}
                  </ul>
                </div>
              );
            })}
          </div>
        </div>
      </div>

      {/* Directory Table (only when backend exposes user listing) */}
      {!usersOp ? (
        <EndpointGapState
          featureName="User & Role Directory"
          hasBaseUrl={Boolean(config.baseUrl)}
          reason={
            config.baseUrl
              ? "The connected backend OpenAPI specification does not expose a user/RBAC listing endpoint (e.g. GET /users)."
              : undefined
          }
        />
      ) : (
        <div className="space-y-3">
          <h2 className="font-gemunu text-[22px] font-medium text-white">Workspace Principals</h2>
          <ApiErrorBanner error={usersQuery.error} onRetry={() => usersQuery.refetch()} />
          {usersQuery.isLoading ? (
            <TableSkeleton rows={4} />
          ) : (
            <ConsoleDataTable
              rows={usersQuery.data?.items ?? []}
              getRowKey={(r, i) => readField(r, "id", "user_id", "email") + i}
              searchPlaceholder="Search users or roles..."
              columns={[
                {
                  key: "id",
                  header: "User ID",
                  mono: true,
                  render: (r) => readField(r, "id", "user_id"),
                },
                {
                  key: "email",
                  header: "Account",
                  render: (r) => readField(r, "email", "username", "name"),
                },
                {
                  key: "role",
                  header: "Role",
                  render: (r) => <StatusBadge value={readField(r, "role", "roles", "user_role")} />,
                },
                {
                  key: "status",
                  header: "Status",
                  render: (r) => <StatusBadge value={readField(r, "status", "active")} />,
                },
              ]}
            />
          )}
        </div>
      )}

      {/* Governance & Audit Logs */}
      {!auditOp ? (
        <EndpointGapState
          featureName="Governance & Audit Logs"
          hasBaseUrl={Boolean(config.baseUrl)}
          reason={
            config.baseUrl
              ? "The connected backend OpenAPI specification does not expose an audit/governance log endpoint (e.g. GET /audit or GET /audit-logs)."
              : undefined
          }
        />
      ) : (
        <div className="space-y-3">
          <h2 className="font-gemunu text-[22px] font-medium text-white">Governance &amp; Audit Logs</h2>
          <ApiErrorBanner error={auditQuery.error} onRetry={() => auditQuery.refetch()} />
          {auditQuery.isLoading ? (
            <TableSkeleton rows={4} />
          ) : (
            <ConsoleDataTable
              rows={auditQuery.data?.items ?? []}
              getRowKey={(r, i) => readField(r, "id", "event_id", "audit_id") + i}
              searchPlaceholder="Search audit events by actor, action, or resource..."
              emptyTitle="No audit events recorded"
              emptyDescription="Governance decisions, approvals, and RBAC changes returned by the Control Plane appear here."
              columns={[
                {
                  key: "action",
                  header: "Action",
                  mono: true,
                  render: (r) => readField(r, "action", "event_type", "event"),
                },
                {
                  key: "actor",
                  header: "Actor",
                  render: (r) => readField(r, "actor", "user_email", "actor_id", "user_id"),
                },
                {
                  key: "resource",
                  header: "Resource",
                  mono: true,
                  render: (r) => readField(r, "resource", "target", "resource_id"),
                },
                {
                  key: "outcome",
                  header: "Outcome",
                  render: (r) => <StatusBadge value={readField(r, "outcome", "status", "decision")} />,
                },
                {
                  key: "timestamp",
                  header: "Timestamp",
                  mono: true,
                  render: (r) => formatTimestamp(r.created_at ?? r.timestamp),
                },
              ]}
            />
          )}
        </div>
      )}

      <AuthModal open={authOpen} onClose={() => setAuthOpen(false)} />
    </div>
  );
};
