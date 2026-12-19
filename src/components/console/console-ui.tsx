/* eslint-disable */
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Info,
  Search,
  Settings,
  ShieldAlert,
  X,
} from "lucide-react";
import { dispatchConsoleOpticalPulse } from "@/components/console/ConsoleTransitionLayer";
import type { ApiClientError } from "@/services/api-client";

export const PageHeader = ({
  title,
  description,
  actions,
  lastUpdated,
}: {
  title: string;
  description: string;
  actions?: ReactNode;
  lastUpdated?: string;
}) => (
  <div className="flex flex-col gap-4 border-b border-solid border-white/16 pb-5 desktop-sm:flex-row desktop-sm:items-end desktop-sm:justify-between">
    <div>
      <h1 className="font-gemunu text-[28px] leading-[32px] font-medium tracking-[-0.02em] text-white ipad:text-[34px] ipad:leading-[38px]">
        {title}
      </h1>
      <p className="mt-1.5 max-w-[68ch] font-geist text-[13.5px] leading-[20px] text-white/65">
        {description}
      </p>
      {lastUpdated && (
        <p className="mt-2 font-geist-mono text-[11px] tabular-nums text-white/45">
          Last updated: {lastUpdated}
        </p>
      )}
    </div>
    {actions && <div className="flex flex-wrap items-center gap-2.5 shrink-0">{actions}</div>}
  </div>
);

export const StatusBadge = ({ value }: { value: string }) => {
  const norm = value.trim().toLowerCase();
  let tone = "border-white/20 text-white/75 bg-white/[0.04]";
  if (
    /pass|verified|signed|active|running|healthy|connected|promoted|resolved|completed|succeeded/.test(
      norm,
    )
  ) {
    tone = "border-[#16A34A]/45 text-[#86EFAC] bg-[#16A34A]/12";
  } else if (/warn|pending|degraded|checking|staging|canary|draft|awaiting/.test(norm)) {
    tone = "border-[#D97706]/45 text-[#FCD34D] bg-[#D97706]/12";
  } else if (/fail|error|revoked|stopped|unreachable|critical|high|breach|rejected/.test(norm)) {
    tone = "border-[#DC2626]/45 text-[#FCA5A5] bg-[#DC2626]/12";
  }

  return (
    <span
      className={`inline-flex items-center whitespace-nowrap border border-solid px-2 py-0.5 font-geist-mono text-[11px] leading-[16px] ${tone}`}
    >
      {value}
    </span>
  );
};

export const ApiErrorBanner = ({
  error,
  onRetry,
}: {
  error: ApiClientError | Error | null | undefined;
  onRetry?: () => void;
}) => {
  if (!error) return null;
  const status = error instanceof Error && "status" in error ? (error as ApiClientError).status : undefined;
  const requestId =
    error instanceof Error && "requestId" in error ? (error as ApiClientError).requestId : undefined;

  return (
    <div
      role="alert"
      className="flex flex-col gap-3 border border-solid border-[#DC2626]/45 bg-[#DC2626]/10 p-4 ipad:flex-row ipad:items-center ipad:justify-between"
    >
      <div className="flex items-start gap-3">
        <AlertTriangle className="mt-0.5 size-4 shrink-0 text-[#FCA5A5]" aria-hidden="true" />
        <div>
          <p className="font-geist text-[13px] font-medium text-white">
            {status ? `API Error (HTTP ${status})` : "Control Plane Request Error"}
          </p>
          <p className="mt-0.5 font-geist text-[12.5px] leading-[18px] text-white/75">
            {error.message}
          </p>
          {requestId && (
            <p className="mt-1 font-geist-mono text-[11px] text-white/50">
              Request ID: {requestId}
            </p>
          )}
        </div>
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="inline-flex h-[40px] shrink-0 cursor-pointer items-center justify-center border border-solid border-white/25 px-4 font-geist text-[12.5px] font-medium text-white transition-colors hover:border-white/60 whitespace-nowrap"
        >
          Retry
        </button>
      )}
    </div>
  );
};

export const EndpointGapState = ({
  featureName,
  reason,
  hasBaseUrl,
}: {
  featureName: string;
  reason?: string;
  hasBaseUrl: boolean;
}) => (
  <div className="console-panel border border-solid border-white/16 p-6 ipad:p-8">
    <div className="flex items-start gap-3.5">
      <ShieldAlert className="mt-0.5 size-5 shrink-0 text-white/55" aria-hidden="true" />
      <div className="min-w-0 flex-1 max-w-[66ch]">
        <h2 className="font-gemunu text-[22px] leading-[26px] font-medium text-white">
          {hasBaseUrl
            ? `${featureName} endpoint unavailable on connected API`
            : `${featureName} requires a connected Control Plane API`}
        </h2>
        <p className="mt-2 font-geist text-[13.5px] leading-[21px] text-white/65">
          {reason ??
            "ModelShip Console never fabricates counts, metrics, or workflow operations. Connect a Control Plane REST API exposing this endpoint in /openapi.json to activate this view."}
        </p>

        <div className="mt-5 flex flex-wrap items-center gap-3">
          <Link
            to="/console/settings"
            className="inline-flex h-[40px] items-center gap-2 border border-solid border-[#dbdbdb] bg-[#d9d9d9] px-4 font-geist text-[13px] font-medium text-[#232323] transition-opacity hover:opacity-90 whitespace-nowrap shrink-0"
          >
            <Settings className="size-4" aria-hidden="true" />
            <span>Configure API Endpoint</span>
          </Link>
          <Link
            to="/console/api-reference"
            className="inline-flex h-[40px] items-center gap-2 border border-solid border-white/25 px-4 font-geist text-[13px] font-medium text-white transition-colors hover:border-white/60 whitespace-nowrap shrink-0"
          >
            <span>Inspect OpenAPI Spec</span>
            <ArrowUpRight className="size-4" aria-hidden="true" />
          </Link>
        </div>
      </div>
    </div>
  </div>
);

export const EmptyWorkspaceState = ({
  title,
  description,
  cliHint,
  action,
}: {
  title: string;
  description: string;
  cliHint?: string;
  action?: ReactNode;
}) => (
  <div className="console-panel border border-solid border-white/16 p-6 ipad:p-8">
    <div className="flex items-start gap-3">
      <Info className="mt-0.5 size-4 shrink-0 text-white/50" aria-hidden="true" />
      <div className="min-w-0 flex-1 max-w-[64ch]">
        <h3 className="font-geist text-[15px] font-medium text-white">{title}</h3>
        <p className="mt-1.5 font-geist text-[13.5px] leading-[20px] text-white/65">
          {description}
        </p>
        {cliHint && (
          <pre className="mt-4 whitespace-pre-wrap break-all border border-solid border-white/14 bg-[#141414] px-3.5 py-2.5 font-geist-mono text-[12px] leading-[18px] text-[#e5e5e5] ipad:whitespace-pre ipad:break-normal ipad:overflow-x-auto">
            <code>{cliHint}</code>
          </pre>
        )}
        {action && <div className="mt-4">{action}</div>}
      </div>
    </div>
  </div>
);

export const TableSkeleton = ({ rows = 5 }: { rows?: number }) => (
  <div
    aria-label="Loading records"
    className="console-panel divide-y divide-white/10 border border-solid border-white/16"
  >
    {Array.from({ length: rows }).map((_, i) => (
      <div key={i} className="flex h-[44px] items-center gap-4 px-4">
        <div className="h-3 w-24 animate-pulse bg-white/10" />
        <div className="h-3 w-40 animate-pulse bg-white/10" />
        <div className="hidden h-3 w-28 animate-pulse bg-white/10 ipad:block" />
        <div className="ml-auto h-3 w-20 animate-pulse bg-white/10" />
      </div>
    ))}
  </div>
);

export interface TableColumn<T> {
  key: string;
  header: string;
  align?: "left" | "right";
  mono?: boolean;
  render: (row: T) => ReactNode;
}

export function ConsoleDataTable<T>({
  rows,
  columns,
  getRowKey,
  searchPlaceholder = "Filter records...",
  filterFn,
  onSelectRow,
  emptyTitle = "No records returned",
  emptyDescription = "This endpoint returned an empty list.",
  cliHint,
}: {
  rows: T[];
  columns: TableColumn<T>[];
  getRowKey: (row: T, index: number) => string;
  searchPlaceholder?: string;
  filterFn?: (row: T, query: string) => boolean;
  onSelectRow?: (row: T) => void;
  emptyTitle?: string;
  emptyDescription?: string;
  cliHint?: string;
}) {
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const pageSize = 25;
  const trimmed = query.trim().toLowerCase();

  const filtered = useMemo(() => {
    if (!trimmed) return rows;
    if (filterFn) return rows.filter((r) => filterFn(r, trimmed));
    return rows.filter((r) => JSON.stringify(r).toLowerCase().includes(trimmed));
  }, [rows, trimmed, filterFn]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const currentPage = Math.min(page, totalPages);
  const pageRows = useMemo(() => {
    if (filtered.length <= pageSize) return filtered;
    const start = (currentPage - 1) * pageSize;
    return filtered.slice(start, start + pageSize);
  }, [filtered, currentPage]);

  if (rows.length === 0) {
    return (
      <EmptyWorkspaceState
        title={emptyTitle}
        description={emptyDescription}
        cliHint={cliHint}
      />
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-col gap-3 ipad:flex-row ipad:items-center ipad:justify-between">
        <div className="relative w-full ipad:max-w-[340px]">
          <Search
            className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-white/40"
            aria-hidden="true"
          />
          <input
            type="search"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setPage(1);
            }}
            placeholder={searchPlaceholder}
            aria-label={searchPlaceholder}
            className="h-[40px] w-full border border-solid border-white/16 bg-[#171717] pr-3 pl-9 font-geist text-[13px] text-white placeholder:text-white/40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
          />
        </div>
        <span className="font-geist-mono text-[12px] tabular-nums text-white/50">
          Showing {pageRows.length} of {filtered.length}
          {filtered.length !== rows.length ? ` (filtered from ${rows.length})` : ""}
        </span>
      </div>

      <div className="console-panel overflow-x-auto border border-solid border-white/16">
        <table className="w-full min-w-[680px] border-collapse text-left">
          <thead>
            <tr className="border-b border-solid border-white/16 bg-[#161616]/75">
              {columns.map((col) => (
                <th
                  key={col.key}
                  className={`px-4 py-2.5 font-geist text-[12px] font-medium text-white/55 whitespace-nowrap ${
                    col.align === "right" ? "text-right" : "text-left"
                  }`}
                >
                  {col.header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-white/10">
            {pageRows.length === 0 ? (
              <tr>
                <td
                  colSpan={columns.length}
                  className="px-4 py-6 text-center font-geist text-[13px] text-white/55"
                >
                  No records match "{query}".
                </td>
              </tr>
            ) : (
              pageRows.map((row, idx) => (
                <tr
                  key={getRowKey(row, (currentPage - 1) * pageSize + idx)}
                  onClick={onSelectRow ? () => onSelectRow(row) : undefined}
                  tabIndex={onSelectRow ? 0 : undefined}
                  onKeyDown={
                    onSelectRow
                      ? (e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            onSelectRow(row);
                          }
                        }
                      : undefined
                  }
                  className={`h-[44px] transition-colors duration-100 ${
                    onSelectRow
                      ? "cursor-pointer hover:bg-white/[0.04] focus-visible:outline-2 focus-visible:outline-inset focus-visible:outline-cyan-400"
                      : "hover:bg-white/[0.02]"
                  }`}
                >
                  {columns.map((col) => (
                    <td
                      key={col.key}
                      className={`px-4 py-2.5 text-[13px] text-white/85 ${
                        col.mono ? "font-geist-mono tabular-nums text-[12px]" : "font-geist"
                      } ${col.align === "right" ? "text-right tabular-nums" : "text-left"}`}
                    >
                      {col.render(row)}
                    </td>
                  ))}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {totalPages > 1 && (
        <div className="flex flex-wrap items-center justify-between gap-3 border border-solid border-white/14 bg-[#161616] px-4 py-2.5">
          <span className="font-geist-mono text-[12px] tabular-nums text-white/55">
            Page {currentPage} of {totalPages}
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={currentPage <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              aria-label="Previous page"
              className="inline-flex h-8 cursor-pointer items-center gap-1 border border-solid border-white/18 px-2.5 font-geist text-[12px] text-white/80 hover:border-cyan-400/50 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <ChevronLeft className="size-3.5" aria-hidden="true" />
              <span>Prev</span>
            </button>
            <button
              type="button"
              disabled={currentPage >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              aria-label="Next page"
              className="inline-flex h-8 cursor-pointer items-center gap-1 border border-solid border-white/18 px-2.5 font-geist text-[12px] text-white/80 hover:border-cyan-400/50 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <span>Next</span>
              <ChevronRight className="size-3.5" aria-hidden="true" />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export const JsonViewer = ({ title, value }: { title?: string; value: unknown }) => (
  <div className="console-panel border border-solid border-white/16">
    {title && (
      <div className="border-b border-solid border-white/12 px-4 py-2 font-geist text-[12px] font-medium text-white/60">
        {title}
      </div>
    )}
    <pre className="max-h-[380px] overflow-auto p-4 font-geist-mono text-[12px] leading-[18px] text-[#e5e5e5]">
      <code>{typeof value === "string" ? value : JSON.stringify(value, null, 2)}</code>
    </pre>
  </div>
);

export const ConfirmActionDialog = ({
  open,
  title,
  description,
  confirmLabel = "Confirm",
  destructive = false,
  pending = false,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  description: string;
  confirmLabel?: string;
  destructive?: boolean;
  pending?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) => {
  const reducedMotion = useReducedMotion();
  const titleId = useId();
  const openerRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!open) return;
    openerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    dispatchConsoleOpticalPulse(1, 0.5);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !pending) onCancel();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      if (openerRef.current && openerRef.current.isConnected) {
        openerRef.current.focus();
      }
    };
  }, [open, pending, onCancel]);

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          role="dialog"
          aria-modal="true"
          aria-labelledby={titleId}
          initial={reducedMotion ? false : { opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16 }}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
          onClick={(e) => {
            if (e.target === e.currentTarget && !pending) onCancel();
          }}
        >
          <motion.div
            initial={reducedMotion ? false : { opacity: 0, scale: 0.97, y: 8 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={reducedMotion ? undefined : { opacity: 0, scale: 0.98, y: 4 }}
            transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
            className="w-full max-w-[460px] border border-solid border-white/22 bg-[#1c1c1c]/95 shadow-2xl backdrop-blur-md"
          >
            <div className="flex items-center justify-between border-b border-solid border-white/14 px-5 py-3.5">
              <h2 id={titleId} className="font-gemunu text-[22px] font-medium text-white">
                {title}
              </h2>
              <button
                type="button"
                disabled={pending}
                onClick={onCancel}
                aria-label="Close confirmation dialog"
                className="inline-flex h-10 w-10 cursor-pointer items-center justify-center border border-solid border-white/16 text-white/75 hover:text-white"
              >
                <X className="size-4" />
              </button>
            </div>

            <div className="p-5">
              <p className="font-geist text-[13.5px] leading-[21px] text-white/75">{description}</p>
              <div className="mt-5 flex items-center justify-end gap-2.5">
                <button
                  type="button"
                  disabled={pending}
                  onClick={onCancel}
                  className="inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid border-white/20 px-4 font-geist text-[13px] font-medium text-white/80 hover:border-white/50 whitespace-nowrap"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={pending}
                  onClick={onConfirm}
                  className={`inline-flex h-[40px] cursor-pointer items-center justify-center border border-solid px-4 font-geist text-[13px] font-medium whitespace-nowrap transition-opacity disabled:opacity-50 ${
                    destructive
                      ? "border-[#DC2626] bg-[#DC2626] text-white hover:opacity-90"
                      : "border-[#d9d9d9] bg-[#d9d9d9] text-[#232323] hover:opacity-90"
                  }`}
                >
                  {pending ? "Processing..." : confirmLabel}
                </button>
              </div>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
};

export const SuccessToastInline = ({ message }: { message: string | null }) => {
  if (!message) return null;
  return (
    <div
      role="status"
      className="flex items-center gap-2 border border-solid border-[#16A34A]/45 bg-[#16A34A]/12 px-3.5 py-2.5 font-geist text-[13px] text-[#86EFAC]"
    >
      <CheckCircle2 className="size-4 shrink-0" aria-hidden="true" />
      <span>{message}</span>
    </div>
  );
};
