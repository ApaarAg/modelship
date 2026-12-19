/* eslint-disable */
import { useEffect, useRef, useState, type ComponentType } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { ConsoleBacklightLayer } from "@/components/console/ConsoleBacklightLayer";
import { ConsoleErrorBoundary } from "@/components/console/ConsoleErrorBoundary";
import {
  ConsoleRouteTransition,
  ConsoleTransitionCanvas,
} from "@/components/console/ConsoleTransitionLayer";
import {
  Activity,
  AlertOctagon,
  ArrowLeft,
  Bell,
  BookOpen,
  Boxes,
  CheckSquare,
  ChevronDown,
  ChevronRight,
  FileOutput,
  FlaskConical,
  KeyRound,
  LayoutDashboard,
  ListChecks,
  LogOut,
  Menu,
  PackageCheck,
  PanelLeftClose,
  PanelLeftOpen,
  Play,
  Rocket,
  RotateCcw,
  Settings,
  TerminalSquare,
  Users,
  X,
} from "lucide-react";
import { useConsoleEnvironment } from "@/hooks/useConsoleEnvironment";
import { SECTION_LABELS } from "@/services/openapi-discovery";
import { AuthModal } from "@/components/console/AuthModal";
import type { ConsoleSectionKey } from "@/types/console";

interface NavItemDef {
  key: ConsoleSectionKey;
  to: string;
  label: string;
  icon: ComponentType<{ className?: string }>;
  end?: boolean;
  adminHint?: boolean;
}

const NAV_GROUPS: Array<{ title: string; items: NavItemDef[] }> = [
  {
    title: "Workspace",
    items: [
      { key: "overview", to: "/console", label: "Overview", icon: LayoutDashboard, end: true },
      { key: "experiments", to: "/console/experiments", label: "Experiments", icon: FlaskConical },
      { key: "models", to: "/console/models", label: "Models", icon: Boxes },
      { key: "candidates", to: "/console/candidates", label: "Candidates", icon: CheckSquare },
    ],
  },
  {
    title: "Release Management",
    items: [
      { key: "releases", to: "/console/releases", label: "Releases", icon: PackageCheck },
      { key: "exports", to: "/console/exports", label: "Exports", icon: FileOutput },
      { key: "deployments", to: "/console/deployments", label: "Deployments", icon: Rocket },
      { key: "rollbacks", to: "/console/rollbacks", label: "Rollbacks", icon: RotateCcw },
    ],
  },
  {
    title: "Operations",
    items: [
      { key: "predictions", to: "/console/predictions", label: "Predictions", icon: TerminalSquare },
      { key: "monitoring", to: "/console/monitoring", label: "Monitoring", icon: Activity },
      { key: "alerts", to: "/console/alerts", label: "Alerts", icon: AlertOctagon },
      { key: "jobs", to: "/console/jobs", label: "Jobs", icon: ListChecks },
    ],
  },
  {
    title: "Developer Tools",
    items: [
      { key: "playground", to: "/console/playground", label: "Playground", icon: Play },
      { key: "api-docs", to: "/console/api-reference", label: "API Reference", icon: BookOpen },
    ],
  },
  {
    title: "Administration",
    items: [
      { key: "access", to: "/console/access", label: "Team & Access", icon: Users, adminHint: true },
      { key: "settings", to: "/console/settings", label: "Settings", icon: Settings },
    ],
  },
];

const safeDecodeSegment = (segment: string): string => {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
};

const resolveBreadcrumbs = (pathname: string): Array<{ label: string; to?: string }> => {
  const clean = pathname.replace(/^\/console\/?/, "");
  if (!clean) return [{ label: "Console" }, { label: "Overview" }];

  const parts = clean.split("/").filter(Boolean);
  const crumbs: Array<{ label: string; to?: string }> = [{ label: "Console", to: "/console" }];

  if (parts[0] === "login") {
    crumbs.push({ label: "Sign In" });
    return crumbs;
  }
  if (parts[0] === "api-reference" || parts[0] === "api-docs") {
    crumbs.push({ label: "API Reference" });
    return crumbs;
  }

  const rootKey = parts[0] as ConsoleSectionKey;
  const rootLabel = SECTION_LABELS[rootKey] ?? safeDecodeSegment(parts[0]);

  if (parts.length === 1) {
    crumbs.push({ label: rootLabel });
  } else if (parts[0] === "experiments" && parts.length >= 4 && parts[2] === "runs") {
    const expId = safeDecodeSegment(parts[1]);
    const runId = safeDecodeSegment(parts[3]);
    crumbs.push({ label: rootLabel, to: "/console/experiments" });
    crumbs.push({ label: expId, to: `/console/experiments/${encodeURIComponent(expId)}` });
    crumbs.push({ label: `Run ${runId}` });
  } else {
    crumbs.push({ label: rootLabel, to: `/console/${parts[0]}` });
    crumbs.push({ label: parts.slice(1).map(safeDecodeSegment).join("/") });
  }
  return crumbs;
};

export const ConsoleLayout = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const {
    config,
    capabilities,
    health,
    isCheckingHealth,
    refetchHealth,
    session,
    authStatus,
    authReason,
    permissions,
    logoutSession,
    availableEnvironments,
    selectedEnvironment,
    setSelectedEnvironment,
    notices,
    clearNotices,
  } = useConsoleEnvironment();

  const [collapsed, setCollapsed] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [noticesOpen, setNoticesOpen] = useState(false);
  const [profileMenuOpen, setProfileMenuOpen] = useState(false);
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const shellRef = useRef<HTMLDivElement | null>(null);
  const profileRef = useRef<HTMLDivElement | null>(null);
  const noticesRef = useRef<HTMLDivElement | null>(null);
  const reducedMotion = useReducedMotion();

  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (profileRef.current && !profileRef.current.contains(e.target as Node)) {
        setProfileMenuOpen(false);
      }
      if (noticesRef.current && !noticesRef.current.contains(e.target as Node)) {
        setNoticesOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setMobileNavOpen(false);
        setNoticesOpen(false);
        setProfileMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, []);

  const breadcrumbs = resolveBreadcrumbs(location.pathname);

  const healthBadge = (() => {
    switch (health.status) {
      case "connected":
        return {
          label: health.latencyMs !== undefined ? `Connected · ${health.latencyMs} ms` : "Connected",
          tone: "border-cyan-400/45 text-cyan-200 bg-cyan-500/10",
        };
      case "checking":
        return {
          label: "Checking API...",
          tone: "border-white/25 text-white/75 bg-white/[0.04]",
        };
      case "degraded":
        return {
          label: health.httpStatus ? `Degraded · HTTP ${health.httpStatus}` : "Degraded",
          tone: "border-[#D97706]/45 text-[#FCD34D] bg-[#D97706]/10",
        };
      case "unreachable":
        return {
          label: "API Unreachable",
          tone: "border-[#DC2626]/45 text-[#FCA5A5] bg-[#DC2626]/10",
        };
      default:
        return {
          label: "API Not Connected",
          tone: "border-white/18 text-white/60 bg-[#171717]",
        };
    }
  })();

  const renderNavContent = (isCompact: boolean, onNavigate?: () => void) => (
    <div className="flex h-full flex-col justify-between">
      <div className="overflow-y-auto px-3 py-4 space-y-5">
        {NAV_GROUPS.map((group) => (
          <div key={group.title}>
            {!isCompact && (
              <p className="px-2.5 pb-1.5 font-geist text-[11px] font-medium text-white/40">
                {group.title}
              </p>
            )}
            <ul className="space-y-0.5">
              {group.items.map((item) => {
                const Icon = item.icon;
                const support = capabilities.sections[item.key];
                const isUnavailable = !support?.supported;
                const roleRestricted = Boolean(item.adminHint && session && !permissions.canManageAccess);

                return (
                  <li key={item.key}>
                    <NavLink
                      to={item.to}
                      end={item.end}
                      onClick={onNavigate}
                      title={
                        isCompact
                          ? `${item.label}${isUnavailable ? " (Unavailable)" : ""}`
                          : undefined
                      }
                      className={({ isActive }) =>
                        `group relative flex min-h-[40px] items-center justify-between gap-2 border border-solid px-2.5 py-2 text-[13px] font-medium transition-colors duration-150 ${
                          isActive
                            ? "border-transparent text-white"
                            : isUnavailable || roleRestricted
                              ? "border-transparent text-white/45 hover:border-white/10 hover:bg-white/[0.02] hover:text-white/70"
                              : "border-transparent text-white/75 hover:border-white/12 hover:bg-white/[0.04] hover:text-white"
                        }`
                      }
                    >
                      {({ isActive }) => (
                        <>
                          {isActive &&
                            (onNavigate || reducedMotion ? (
                              <span
                                aria-hidden="true"
                                className="pointer-events-none absolute inset-0 border border-solid border-cyan-400/50 border-l-2 border-l-cyan-400 bg-cyan-500/[0.08]"
                              />
                            ) : (
                              <motion.span
                                layoutId="console-sidebar-active"
                                transition={{ type: "spring", stiffness: 460, damping: 38 }}
                                aria-hidden="true"
                                className="pointer-events-none absolute inset-0 border border-solid border-cyan-400/50 border-l-2 border-l-cyan-400 bg-cyan-500/[0.08]"
                              />
                            ))}
                          <span className="relative z-10 flex min-w-0 items-center gap-2.5">
                            <Icon
                              className={`size-4 shrink-0 ${isActive ? "text-cyan-300" : ""}`}
                              aria-hidden="true"
                            />
                            {!isCompact && (
                              <span className="truncate font-geist">{item.label}</span>
                            )}
                          </span>
                          {!isCompact && isUnavailable && (
                            <span className="relative z-10 shrink-0 font-geist-mono text-[10px] text-white/35">
                              Unavailable
                            </span>
                          )}
                          {!isCompact && !isUnavailable && roleRestricted && (
                            <span className="relative z-10 shrink-0 font-geist-mono text-[10px] text-amber-300/70">
                              Role
                            </span>
                          )}
                        </>
                      )}
                    </NavLink>
                  </li>
                );
              })}

              {group.title === "Administration" && (
                <li>
                  {session ? (
                    <button
                      type="button"
                      onClick={() => {
                        onNavigate?.();
                        logoutSession();
                      }}
                      title={isCompact ? "Logout" : undefined}
                      className="flex min-h-[40px] w-full cursor-pointer items-center gap-2.5 border border-transparent px-2.5 py-2 text-left font-geist text-[13px] font-medium text-white/70 transition-colors hover:border-white/12 hover:bg-white/[0.04] hover:text-white"
                    >
                      <LogOut className="size-4 shrink-0" aria-hidden="true" />
                      {!isCompact && <span>Logout</span>}
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={!capabilities.auth.login}
                      onClick={() => {
                        onNavigate?.();
                        setAuthModalOpen(true);
                      }}
                      title={isCompact ? "Sign In" : undefined}
                      className="flex min-h-[40px] w-full cursor-pointer items-center justify-between gap-2 border border-transparent px-2.5 py-2 text-left font-geist text-[13px] font-medium text-white/75 transition-colors hover:border-white/12 hover:bg-white/[0.04] hover:text-white disabled:cursor-not-allowed disabled:opacity-45"
                    >
                      <span className="flex items-center gap-2.5">
                        <KeyRound className="size-4 shrink-0" aria-hidden="true" />
                        {!isCompact && <span>Sign In</span>}
                      </span>
                      {!isCompact && !capabilities.auth.login && (
                        <span className="font-geist-mono text-[10px] text-white/35">
                          Unavailable
                        </span>
                      )}
                    </button>
                  )}
                </li>
              )}
            </ul>
          </div>
        ))}
      </div>

      <div className="border-t border-solid border-white/14 p-3">
        <Link
          to="/"
          onClick={onNavigate}
          className="flex min-h-[40px] items-center gap-2.5 border border-solid border-white/14 px-2.5 py-2 font-geist text-[12.5px] font-medium text-white/70 transition-colors hover:border-cyan-400/45 hover:text-white"
        >
          <ArrowLeft className="size-4 shrink-0" aria-hidden="true" />
          {!isCompact && <span className="whitespace-nowrap">Back to ModelShip Site</span>}
        </Link>
      </div>
    </div>
  );

  return (
    <div
      ref={shellRef}
      data-testid="console-shell"
      className="console-shell-backlight relative flex min-h-dvh w-full bg-[#141414] text-white"
    >
      <ConsoleBacklightLayer shellRef={shellRef} />

      {/* Desktop Fixed/Collapsible Sidebar */}
      <aside
        aria-label="Console navigation"
        className={`relative z-10 hidden shrink-0 flex-col border-r border-solid border-white/16 bg-[#161616]/82 backdrop-blur-[2px] transition-[width] duration-150 desktop-sm:flex ${
          collapsed ? "w-[68px]" : "w-[278px]"
        }`}
      >
        <div className="flex h-[64px] shrink-0 items-center justify-between border-b border-solid border-white/16 px-4">
          {!collapsed && (
            <Link to="/console" className="min-w-0">
              <div className="font-gemunu text-[22px] leading-[22px] font-bold tracking-[-0.02em] text-white">
                ModelShip
              </div>
              <div className="mt-0.5 flex items-center gap-1.5 font-geist-mono text-[10px] tracking-[0.08em] uppercase text-white/45">
                <span className="inline-block size-1.5 bg-cyan-400" aria-hidden="true" />
                <span>Developer Console</span>
              </div>
            </Link>
          )}
          <button
            type="button"
            onClick={() => setCollapsed((c) => !c)}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            className="inline-flex h-10 w-10 shrink-0 cursor-pointer items-center justify-center border border-solid border-white/14 text-white/70 hover:border-cyan-400/50 hover:text-white"
          >
            {collapsed ? <PanelLeftOpen className="size-4" /> : <PanelLeftClose className="size-4" />}
          </button>
        </div>

        <div className="min-h-0 flex-1">{renderNavContent(collapsed)}</div>
      </aside>

      {/* Mobile/Tablet Slide-Over Sidebar */}
      <AnimatePresence>
        {mobileNavOpen && (
          <motion.div
            role="dialog"
            aria-modal="true"
            aria-label="Mobile navigation"
            initial={reducedMotion ? false : { opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.18 }}
            className="fixed inset-0 z-50 flex bg-black/75 desktop-sm:hidden"
            onClick={(e) => {
              if (e.target === e.currentTarget) setMobileNavOpen(false);
            }}
          >
            <motion.aside
              aria-label="Mobile Console navigation"
              initial={reducedMotion ? false : { x: "-100%" }}
              animate={{ x: 0 }}
              exit={reducedMotion ? undefined : { x: "-100%" }}
              transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
              className="flex h-full w-[278px] flex-col border-r border-solid border-white/16 bg-[#171717]"
            >
              <div className="flex h-[64px] items-center justify-between border-b border-solid border-white/16 px-4">
                <div>
                  <div className="font-gemunu text-[22px] leading-[22px] font-bold text-white">
                    ModelShip
                  </div>
                  <div className="mt-0.5 flex items-center gap-1.5 font-geist-mono text-[10px] tracking-[0.08em] uppercase text-white/45">
                    <span className="inline-block size-1.5 bg-cyan-400" aria-hidden="true" />
                    <span>Developer Console</span>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setMobileNavOpen(false)}
                  aria-label="Close navigation drawer"
                  className="inline-flex h-10 w-10 cursor-pointer items-center justify-center border border-solid border-white/16 text-white/75"
                >
                  <X className="size-4" />
                </button>
              </div>
              <div className="min-h-0 flex-1">
                {renderNavContent(false, () => setMobileNavOpen(false))}
              </div>
            </motion.aside>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Main Content Shell */}
      <div className="relative z-10 flex min-w-0 flex-1 flex-col bg-transparent">
        {/* Top Bar */}
        <header className="relative z-20 flex h-[64px] shrink-0 items-center justify-between gap-4 border-b border-solid border-white/16 bg-[#181818]/82 px-4 backdrop-blur-[2px] ipad:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              aria-label="Open navigation menu"
              className="inline-flex h-10 w-10 shrink-0 cursor-pointer items-center justify-center border border-solid border-white/16 text-white desktop-sm:hidden"
            >
              <Menu className="size-4" />
            </button>

            <div className="hidden min-w-0 items-center gap-2 border-r border-solid border-white/14 pr-3 ipad:flex">
              <span className="truncate font-geist text-[13px] font-medium text-white">
                {capabilities.apiTitle ?? "Default Workspace"}
              </span>
            </div>

            <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 text-[12.5px]">
              {breadcrumbs.map((crumb, idx) => {
                const isLast = idx === breadcrumbs.length - 1;
                return (
                  <span
                    key={`${crumb.label}-${idx}`}
                    className={`min-w-0 items-center gap-1.5 ${
                      isLast ? "flex" : "hidden ipad:flex"
                    }`}
                  >
                    {idx > 0 && (
                      <ChevronRight
                        className="hidden size-3.5 shrink-0 text-white/35 ipad:inline"
                        aria-hidden="true"
                      />
                    )}
                    {crumb.to ? (
                      <Link
                        to={crumb.to}
                        className="truncate font-geist text-white/60 hover:text-white"
                      >
                        {crumb.label}
                      </Link>
                    ) : (
                      <span className="truncate font-geist font-medium text-white">
                        {crumb.label}
                      </span>
                    )}
                  </span>
                );
              })}
            </nav>
          </div>

          <div className="flex shrink-0 items-center gap-2.5">
            {/* Conditional Backend-Supported Environment Selector */}
            {availableEnvironments.length > 0 && (
              <label className="hidden items-center gap-2 border border-solid border-white/16 bg-[#171717] px-2.5 ipad:inline-flex">
                <span className="font-geist-mono text-[10.5px] uppercase text-white/45">Env</span>
                <select
                  aria-label="Workspace environment"
                  value={selectedEnvironment}
                  onChange={(e) => setSelectedEnvironment(e.target.value)}
                  className="h-[34px] cursor-pointer bg-transparent font-geist-mono text-[12px] text-cyan-200 focus:outline-none"
                >
                  <option value="all" className="bg-[#171717] text-white">
                    all
                  </option>
                  {availableEnvironments.map((env) => (
                    <option key={env} value={env} className="bg-[#171717] text-white">
                      {env}
                    </option>
                  ))}
                </select>
              </label>
            )}

            {/* Real API Connection Status */}
            <button
              type="button"
              onClick={() => {
                if (config.baseUrl) {
                  refetchHealth();
                } else {
                  navigate("/console/settings");
                }
              }}
              title={
                config.baseUrl
                  ? `${config.baseUrl} — ${health.message} (click to re-probe)`
                  : "No Control Plane URL configured — open Settings to connect"
              }
              className={`hidden h-[36px] cursor-pointer items-center gap-2 border border-solid px-2.5 font-geist-mono text-[11.5px] whitespace-nowrap ipad:inline-flex ${healthBadge.tone}`}
            >
              <span>{isCheckingHealth ? "Checking API..." : healthBadge.label}</span>
            </button>

            {/* Notifications Entry Point */}
            <div ref={noticesRef} className="relative">
              <button
                type="button"
                onClick={() => {
                  setNoticesOpen((o) => !o);
                  setProfileMenuOpen(false);
                }}
                aria-label="Activity notifications"
                className="relative inline-flex h-10 w-10 cursor-pointer items-center justify-center border border-solid border-white/16 text-white/75 hover:border-cyan-400/50 hover:text-white"
              >
                <Bell className="size-4" />
                {notices.length > 0 && (
                  <span className="absolute -top-1 -right-1 flex h-4 min-w-[16px] items-center justify-center bg-cyan-400 px-1 font-geist-mono text-[10px] font-semibold text-[#111418]">
                    {notices.length}
                  </span>
                )}
              </button>

              <AnimatePresence>
                {noticesOpen && (
                  <motion.div
                    role="region"
                    aria-label="Session activity notifications"
                    initial={reducedMotion ? false : { opacity: 0, y: -6, scale: 0.98 }}
                    animate={{ opacity: 1, y: 0, scale: 1 }}
                    exit={reducedMotion ? undefined : { opacity: 0, y: -4, scale: 0.98 }}
                    transition={{ duration: 0.16, ease: [0.22, 1, 0.36, 1] }}
                    className="absolute right-0 mt-2 w-[320px] border border-solid border-white/22 bg-[#1a1a1a]/95 shadow-2xl backdrop-blur-md"
                  >
                    <div className="flex items-center justify-between border-b border-solid border-white/14 px-4 py-2.5">
                      <span className="font-geist text-[12.5px] font-medium text-white">
                        Session Activity
                      </span>
                      {notices.length > 0 && (
                        <button
                          type="button"
                          onClick={clearNotices}
                          className="cursor-pointer font-geist text-[11.5px] text-white/55 hover:text-white"
                        >
                          Clear
                        </button>
                      )}
                    </div>
                    <div className="max-h-[300px] divide-y divide-white/10 overflow-y-auto">
                      {notices.length === 0 ? (
                        <p className="p-4 font-geist text-[12.5px] text-white/50">
                          No session actions recorded yet.
                        </p>
                      ) : (
                        notices.map((n) => (
                          <div key={n.id} className="p-3.5">
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-geist text-[12.5px] font-medium text-white">
                                {n.title}
                              </span>
                              <span className="font-geist-mono text-[10.5px] text-white/40">
                                {n.timestamp.slice(11, 19)}Z
                              </span>
                            </div>
                            <p className="mt-1 font-geist text-[12px] text-white/65">{n.detail}</p>
                          </div>
                        ))
                      )}
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>
            </div>

            {/* User Profile Menu */}
            <div ref={profileRef} className="relative">
              {session ? (
                <button
                  type="button"
                  onClick={() => {
                    setProfileMenuOpen((o) => !o);
                    setNoticesOpen(false);
                  }}
                  aria-expanded={profileMenuOpen}
                  aria-label="User profile menu"
                  className="inline-flex h-10 cursor-pointer items-center gap-2 border border-solid border-cyan-400/35 bg-[#171717] px-3 font-geist text-[12.5px] text-white hover:border-cyan-400/70 whitespace-nowrap shrink-0"
                >
                  <span className="hidden max-w-[140px] truncate ipad:inline">
                    {session.user?.email ?? session.user?.username ?? "Authenticated"}
                  </span>
                  <span className="font-geist-mono text-[11px] text-cyan-300">
                    {permissions.role}
                  </span>
                  <ChevronDown className="size-3.5 text-white/55" aria-hidden="true" />
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => setAuthModalOpen(true)}
                  aria-label={capabilities.auth.login ? "Sign In" : "Unauthenticated session status"}
                  className="inline-flex h-10 cursor-pointer items-center gap-2 border border-solid border-white/25 px-3 font-geist text-[12.5px] font-medium text-white hover:border-cyan-400/60 whitespace-nowrap shrink-0"
                >
                  {capabilities.auth.login ? (
                    <span>Sign In</span>
                  ) : (
                    <>
                      <span className="ipad:hidden">Auth</span>
                      <span className="hidden ipad:inline">Unauthenticated</span>
                    </>
                  )}
                </button>
              )}

              <AnimatePresence>
                {session && profileMenuOpen && (
                  <motion.div
                    role="menu"
                    aria-label="User account actions"
                    initial={reducedMotion ? false : { opacity: 0, y: -6, scale: 0.98 }}
                    animate={{ opacity: 1, y: 0, scale: 1 }}
                    exit={reducedMotion ? undefined : { opacity: 0, y: -4, scale: 0.98 }}
                    transition={{ duration: 0.16, ease: [0.22, 1, 0.36, 1] }}
                    className="absolute right-0 mt-2 w-[260px] border border-solid border-white/22 bg-[#1a1a1a]/95 shadow-2xl backdrop-blur-md"
                  >
                    <div className="border-b border-solid border-white/14 px-4 py-3">
                      <p className="truncate font-geist text-[13px] font-medium text-white">
                        {session.user?.name ?? session.user?.email ?? session.user?.username ?? "Operator"}
                      </p>
                      <p className="mt-0.5 font-geist-mono text-[11px] text-cyan-300">
                        Role: {permissions.role}
                      </p>
                    </div>
                    <div className="p-1.5 space-y-0.5">
                      <Link
                        role="menuitem"
                        to="/console/access"
                        onClick={() => setProfileMenuOpen(false)}
                        className="flex items-center gap-2 px-3 py-2 font-geist text-[12.5px] text-white/80 hover:bg-white/[0.06] hover:text-white"
                      >
                        <Users className="size-3.5" aria-hidden="true" />
                        <span>Team & Access</span>
                      </Link>
                      <Link
                        role="menuitem"
                        to="/console/settings"
                        onClick={() => setProfileMenuOpen(false)}
                        className="flex items-center gap-2 px-3 py-2 font-geist text-[12.5px] text-white/80 hover:bg-white/[0.06] hover:text-white"
                      >
                        <Settings className="size-3.5" aria-hidden="true" />
                        <span>API Settings</span>
                      </Link>
                      <button
                        type="button"
                        role="menuitem"
                        onClick={() => {
                          setProfileMenuOpen(false);
                          logoutSession();
                        }}
                        className="flex w-full cursor-pointer items-center gap-2 px-3 py-2 text-left font-geist text-[12.5px] text-[#FCA5A5] hover:bg-[#DC2626]/10"
                      >
                        <LogOut className="size-3.5" aria-hidden="true" />
                        <span>Sign Out</span>
                      </button>
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          </div>
        </header>

        {/* Expired / Revoked Session Banner */}
        {(authStatus === "expired" || authStatus === "revoked") && location.pathname !== "/console/login" && (
          <div
            role="status"
            className="relative z-10 flex flex-wrap items-center justify-between gap-3 border-b border-solid border-amber-500/40 bg-amber-500/10 px-4 py-2.5 font-geist text-[12.5px] text-amber-100 ipad:px-6"
          >
            <span>
              {authReason ?? "Your authenticated session ended. Sign in again to restore protected access."}
            </span>
            <Link
              to="/console/login"
              state={{ from: location }}
              className="border border-solid border-cyan-400/55 bg-cyan-500/[0.14] px-3 py-1 font-geist text-[12px] font-medium text-cyan-100 hover:bg-cyan-500/[0.22]"
            >
              Sign In
            </Link>
          </div>
        )}

        {/* Scrollable Workspace Viewport + vgpu Optical Transition Overlay */}
        <div className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          <ConsoleTransitionCanvas />
          <main className="min-w-0 flex-1 overflow-y-auto p-4 ipad:p-6 desktop-sm:p-8">
            <div className="mx-auto w-full max-w-[1320px]">
              <ConsoleErrorBoundary>
                <ConsoleRouteTransition />
              </ConsoleErrorBoundary>
            </div>
          </main>
        </div>
      </div>

      <AuthModal open={authModalOpen} onClose={() => setAuthModalOpen(false)} />
    </div>
  );
};
