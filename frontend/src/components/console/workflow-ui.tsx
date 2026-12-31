/* eslint-disable */
import { useState, type ReactNode } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  Download,
  FileBox,
  Search,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import {
  ApiErrorBanner,
  ConfirmActionDialog,
  ConsoleDataTable,
  EmptyWorkspaceState,
  TableSkeleton,
} from "@/components/console/console-ui";
import type {
  ArtifactViewItem,
  ComparisonMetricRow,
  ComparisonParamRow,
  GateCheckItem,
  VerificationCheckItem,
} from "@/services/ml-workflow-helpers";
import { isLowerBetterMetric, mapCandidateStatusDisplay } from "@/services/ml-workflow-helpers";

export {
  ApiErrorBanner as ErrorPanel,
  ConfirmActionDialog as ConfirmationDialog,
  ConsoleDataTable as DataTable,
  EmptyWorkspaceState as EmptyState,
  TableSkeleton as LoadingSkeleton,
};

const CHART_PALETTE = ["#22d3ee", "#e4e4e7", "#67e8f9", "#a1a1aa", "#06b6d4"];

export const MetricCard = ({
  label,
  value,
  sublabel,
  accent = false,
}: {
  label: string;
  value: string | number;
  sublabel?: string;
  accent?: boolean;
}) => (
  <div className="console-panel border border-solid border-white/16 p-4">
    <p className="font-geist text-[11.5px] font-medium text-white/55">{label}</p>
    <p
      className={`mt-2 font-gemunu text-[28px] leading-[30px] font-semibold tabular-nums ${
        accent ? "text-cyan-300" : "text-white"
      }`}
    >
      {value}
    </p>
    {sublabel && (
      <p className="mt-1 truncate font-geist-mono text-[11px] text-white/45">{sublabel}</p>
    )}
  </div>
);

export const StatusIndicator = ({
  value,
  showRaw = false,
}: {
  value: unknown;
  showRaw?: boolean;
}) => {
  const mapped = mapCandidateStatusDisplay(value);
  const toneClass =
    mapped.tone === "pass"
      ? "border-[#16A34A]/45 text-[#86EFAC] bg-[#16A34A]/12"
      : mapped.tone === "fail"
        ? "border-[#DC2626]/45 text-[#FCA5A5] bg-[#DC2626]/12"
        : mapped.tone === "pending"
          ? "border-[#D97706]/45 text-[#FCD34D] bg-[#D97706]/12"
          : "border-white/20 text-white/75 bg-white/[0.04]";

  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      <span
        className={`inline-flex items-center whitespace-nowrap border border-solid px-2 py-0.5 font-geist-mono text-[11px] leading-[16px] ${toneClass}`}
      >
        {mapped.label}
      </span>
      {showRaw && mapped.raw !== "—" && mapped.raw.toLowerCase() !== mapped.label.toLowerCase() && (
        <span className="font-geist-mono text-[10.5px] text-white/40">({mapped.raw})</span>
      )}
    </span>
  );
};

export const SearchInput = ({
  value,
  onChange,
  placeholder = "Search...",
  ariaLabel,
}: {
  value: string;
  onChange: (next: string) => void;
  placeholder?: string;
  ariaLabel?: string;
}) => (
  <div className="relative w-full ipad:max-w-[340px]">
    <Search
      className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-white/40"
      aria-hidden="true"
    />
    <input
      type="search"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      placeholder={placeholder}
      aria-label={ariaLabel ?? placeholder}
      className="h-[40px] w-full border border-solid border-white/16 bg-[#171717] pr-3 pl-9 font-geist text-[13px] text-white placeholder:text-white/40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-cyan-400"
    />
  </div>
);

export const FilterBar = ({
  children,
  meta,
}: {
  children: ReactNode;
  meta?: ReactNode;
}) => (
  <div className="console-panel flex flex-col gap-3 border border-solid border-white/16 p-3.5 desktop-sm:flex-row desktop-sm:items-center desktop-sm:justify-between">
    <div className="flex flex-1 flex-wrap items-center gap-2.5">{children}</div>
    {meta && (
      <div className="shrink-0 font-geist-mono text-[12px] tabular-nums text-white/50">{meta}</div>
    )}
  </div>
);

export const Pagination = ({
  currentPage,
  totalPages,
  totalItems,
  pageSize,
  onPageChange,
}: {
  currentPage: number;
  totalPages: number;
  totalItems: number;
  pageSize: number;
  onPageChange: (next: number) => void;
}) => {
  if (totalPages <= 1 && totalItems <= pageSize) return null;
  const start = totalItems === 0 ? 0 : (currentPage - 1) * pageSize + 1;
  const end = Math.min(totalItems, currentPage * pageSize);

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border border-solid border-white/14 bg-[#161616] px-4 py-2.5">
      <span className="font-geist-mono text-[12px] tabular-nums text-white/55">
        Showing {start}–{end} of {totalItems}
      </span>
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          disabled={currentPage <= 1}
          onClick={() => onPageChange(currentPage - 1)}
          aria-label="Previous page"
          className="inline-flex h-8 cursor-pointer items-center gap-1 border border-solid border-white/18 px-2.5 font-geist text-[12px] text-white/80 hover:border-cyan-400/50 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <ChevronLeft className="size-3.5" aria-hidden="true" />
          <span>Prev</span>
        </button>
        <span className="px-2 font-geist-mono text-[12px] tabular-nums text-white/75">
          {currentPage} / {totalPages}
        </span>
        <button
          type="button"
          disabled={currentPage >= totalPages}
          onClick={() => onPageChange(currentPage + 1)}
          aria-label="Next page"
          className="inline-flex h-8 cursor-pointer items-center gap-1 border border-solid border-white/18 px-2.5 font-geist text-[12px] text-white/80 hover:border-cyan-400/50 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <span>Next</span>
          <ChevronRight className="size-3.5" aria-hidden="true" />
        </button>
      </div>
    </div>
  );
};

export const KeyValueTable = ({
  title,
  entries,
  emptyMessage = "No configuration parameters returned by the API.",
}: {
  title?: string;
  entries: Array<{ key: string; value: ReactNode; mono?: boolean }>;
  emptyMessage?: string;
}) => (
  <div className="console-panel border border-solid border-white/16">
    {title && (
      <div className="border-b border-solid border-white/14 bg-[#161616]/75 px-4 py-2.5 font-geist text-[12.5px] font-medium text-white/75">
        {title}
      </div>
    )}
    {entries.length === 0 ? (
      <p className="p-4 font-geist text-[13px] text-white/50">{emptyMessage}</p>
    ) : (
      <dl className="divide-y divide-white/10">
        {entries.map((entry) => (
          <div
            key={entry.key}
            className="grid grid-cols-1 gap-1 px-4 py-2.5 ipad:grid-cols-[220px_1fr] ipad:items-center ipad:gap-4"
          >
            <dt className="truncate font-geist-mono text-[12px] text-white/55">{entry.key}</dt>
            <dd
              className={`min-w-0 break-words text-[13px] text-white/90 ${
                entry.mono ? "font-geist-mono tabular-nums text-[12px]" : "font-geist"
              }`}
            >
              {entry.value}
            </dd>
          </div>
        ))}
      </dl>
    )}
  </div>
);

export const MetricChart = ({
  title,
  subtitle,
  type = "line",
  data,
  seriesKeys,
  xKey = "step",
}: {
  title: string;
  subtitle?: string;
  type?: "line" | "bar";
  data: Array<Record<string, number | string | undefined>>;
  seriesKeys: string[];
  xKey?: string;
}) => {
  if (data.length === 0 || seriesKeys.length === 0) {
    return (
      <div className="console-panel border border-solid border-white/16 p-5">
        <h3 className="font-gemunu text-[20px] font-medium text-white">{title}</h3>
        <p className="mt-2 font-geist text-[13px] text-white/55">
          No chartable numerical time-series metrics returned by the backend for this record.
        </p>
      </div>
    );
  }

  return (
    <div className="console-panel border border-solid border-white/16 p-5">
      <div className="mb-4 flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="font-gemunu text-[20px] font-medium text-white">{title}</h3>
        {subtitle && <span className="font-geist-mono text-[11px] text-white/45">{subtitle}</span>}
      </div>
      <div className="h-[240px] w-full">
        <ResponsiveContainer width="100%" height="100%">
          {type === "bar" ? (
            <BarChart data={data}>
              <CartesianGrid stroke="rgba(255,255,255,0.08)" vertical={false} />
              <XAxis dataKey={xKey} stroke="#9ca3af" fontSize={11} />
              <YAxis stroke="#9ca3af" fontSize={11} />
              <Tooltip
                contentStyle={{
                  backgroundColor: "#141414",
                  borderColor: "rgba(255,255,255,0.22)",
                  fontSize: "12px",
                  color: "#ffffff",
                }}
              />
              <Legend wrapperStyle={{ fontSize: "11px" }} />
              {seriesKeys.map((key, idx) => (
                <Bar
                  key={key}
                  dataKey={key}
                  fill={CHART_PALETTE[idx % CHART_PALETTE.length]}
                  radius={[0, 0, 0, 0]}
                />
              ))}
            </BarChart>
          ) : (
            <LineChart data={data}>
              <CartesianGrid stroke="rgba(255,255,255,0.08)" vertical={false} />
              <XAxis dataKey={xKey} stroke="#9ca3af" fontSize={11} />
              <YAxis stroke="#9ca3af" fontSize={11} />
              <Tooltip
                contentStyle={{
                  backgroundColor: "#141414",
                  borderColor: "rgba(255,255,255,0.22)",
                  fontSize: "12px",
                  color: "#ffffff",
                }}
              />
              <Legend wrapperStyle={{ fontSize: "11px" }} />
              {seriesKeys.map((key, idx) => (
                <Line
                  key={key}
                  type="monotone"
                  dataKey={key}
                  stroke={CHART_PALETTE[idx % CHART_PALETTE.length]}
                  strokeWidth={1.75}
                  dot={{ r: 2.5 }}
                  connectNulls={false}
                />
              ))}
            </LineChart>
          )}
        </ResponsiveContainer>
      </div>
    </div>
  );
};

export const ArtifactList = ({
  artifacts,
  onDownload,
  downloadingId,
}: {
  artifacts: ArtifactViewItem[];
  onDownload?: (artifact: ArtifactViewItem) => void;
  downloadingId?: string | null;
}) => {
  if (artifacts.length === 0) {
    return (
      <EmptyWorkspaceState
        title="No artifacts attached"
        description="No artifact descriptors were returned for this record."
      />
    );
  }

  return (
    <div className="console-panel overflow-x-auto border border-solid border-white/16">
      <table className="w-full min-w-[600px] border-collapse text-left">
        <thead>
          <tr className="border-b border-solid border-white/16 bg-[#161616]/75 font-geist text-[12px] font-medium text-white/55">
            <th className="px-4 py-2.5">Artifact</th>
            <th className="px-4 py-2.5">Type</th>
            <th className="px-4 py-2.5">Size</th>
            <th className="px-4 py-2.5">Digest / Ref</th>
            <th className="px-4 py-2.5 text-right">Action</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-white/10">
          {artifacts.map((art) => (
            <tr key={art.id} className="h-[46px] hover:bg-white/[0.02]">
              <td className="px-4 py-2.5 font-geist text-[13px] font-medium text-white">
                <span className="inline-flex items-center gap-2">
                  <FileBox className="size-4 text-cyan-300" aria-hidden="true" />
                  <span>{art.name}</span>
                </span>
              </td>
              <td className="px-4 py-2.5 font-geist-mono text-[12px] text-white/70">{art.type}</td>
              <td className="px-4 py-2.5 font-geist-mono text-[12px] tabular-nums text-white/75">
                {art.sizeLabel}
              </td>
              <td className="px-4 py-2.5 font-geist-mono text-[11.5px] text-white/55">
                {art.sha256 ? `${art.sha256.slice(0, 14)}…` : art.opaqueRef ?? "Opaque ref"}
              </td>
              <td className="px-4 py-2.5 text-right">
                {onDownload && art.downloadable ? (
                  <button
                    type="button"
                    disabled={downloadingId === art.id}
                    onClick={() => onDownload(art)}
                    className="inline-flex h-8 cursor-pointer items-center gap-1.5 border border-solid border-cyan-400/45 bg-cyan-500/10 px-2.5 font-geist text-[12px] text-cyan-100 hover:bg-cyan-500/20 disabled:opacity-50"
                  >
                    <Download className="size-3.5" aria-hidden="true" />
                    <span>{downloadingId === art.id ? "Fetching..." : "Download"}</span>
                  </button>
                ) : (
                  <span className="font-geist-mono text-[11px] text-white/40">Unavailable</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};

export const RunComparisonTable = ({
  runIds,
  metricRows,
  parameterRows,
}: {
  runIds: string[];
  metricRows: ComparisonMetricRow[];
  parameterRows: ComparisonParamRow[];
}) => {
  const [onlyDiffs, setOnlyDiffs] = useState(false);
  const shownParams = onlyDiffs ? parameterRows.filter((p) => p.differs) : parameterRows;

  return (
    <div className="space-y-5">
      <div className="console-panel overflow-x-auto border border-solid border-white/16">
        <div className="border-b border-solid border-white/14 bg-[#161616]/75 px-4 py-2.5 font-geist text-[12.5px] font-medium text-white/75">
          Comparable Numerical Metrics
        </div>
        {metricRows.length === 0 ? (
          <p className="p-4 font-geist text-[13px] text-white/55">
            Selected runs share no comparable numeric metrics. Missing metrics are never coerced to 0.
          </p>
        ) : (
          <table className="w-full min-w-[540px] border-collapse text-left">
            <thead>
              <tr className="border-b border-solid border-white/14 font-geist text-[12px] font-medium text-white/55">
                <th className="px-4 py-2.5">Metric</th>
                {runIds.map((id) => (
                  <th key={id} className="px-4 py-2.5 font-geist-mono text-white/80">
                    {id}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-white/10">
              {metricRows.map((row) => {
                const lowerIsBetter = isLowerBetterMetric(row.metric);
                const bestVal = lowerIsBetter ? row.min : row.max;
                return (
                  <tr key={row.metric} className="h-[40px] hover:bg-white/[0.02]">
                    <td className="px-4 py-2 font-geist-mono text-[12px] text-white/80">
                      {row.metric}
                      {lowerIsBetter && (
                        <span className="ml-1.5 text-[10px] text-white/40">↓</span>
                      )}
                    </td>
                    {runIds.map((id) => {
                      const val = row.values[id];
                      const isBest =
                        val !== undefined &&
                        bestVal !== undefined &&
                        val === bestVal &&
                        row.max !== row.min;
                      return (
                        <td
                          key={id}
                          className={`px-4 py-2 font-geist-mono text-[12px] tabular-nums ${
                            isBest ? "text-cyan-300 font-semibold" : "text-white/75"
                          }`}
                        >
                          {val !== undefined ? val.toFixed(4).replace(/\.?0+$/, "") : "—"}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      <div className="console-panel overflow-x-auto border border-solid border-white/16">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-solid border-white/14 bg-[#161616]/75 px-4 py-2.5">
          <span className="font-geist text-[12.5px] font-medium text-white/75">
            Parameter Differences
          </span>
          <label className="inline-flex cursor-pointer items-center gap-2 font-geist text-[12px] text-white/65">
            <input
              type="checkbox"
              checked={onlyDiffs}
              onChange={(e) => setOnlyDiffs(e.target.checked)}
              className="accent-cyan-400"
            />
            <span>Differences only</span>
          </label>
        </div>
        {shownParams.length === 0 ? (
          <p className="p-4 font-geist text-[13px] text-white/55">
            {onlyDiffs
              ? "No differing parameters across the selected runs."
              : "No configuration parameters recorded for the selected runs."}
          </p>
        ) : (
          <table className="w-full min-w-[540px] border-collapse text-left">
            <thead>
              <tr className="border-b border-solid border-white/14 font-geist text-[12px] font-medium text-white/55">
                <th className="px-4 py-2.5">Parameter</th>
                {runIds.map((id) => (
                  <th key={id} className="px-4 py-2.5 font-geist-mono text-white/80">
                    {id}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-white/10">
              {shownParams.map((row) => (
                <tr
                  key={row.parameter}
                  className={`h-[40px] ${row.differs ? "bg-cyan-500/[0.04]" : ""}`}
                >
                  <td className="px-4 py-2 font-geist-mono text-[12px] text-white/80">
                    {row.parameter}
                  </td>
                  {runIds.map((id) => (
                    <td
                      key={id}
                      className={`px-4 py-2 font-geist-mono text-[12px] ${
                        row.differs ? "text-cyan-200" : "text-white/65"
                      }`}
                    >
                      {row.values[id] ?? "—"}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
};

export const GateResultCard = ({ gate }: { gate: GateCheckItem }) => {
  const tone =
    gate.decision === "PASS"
      ? "border-[#16A34A]/45 bg-[#16A34A]/[0.07]"
      : gate.decision === "FAIL"
        ? "border-[#DC2626]/45 bg-[#DC2626]/[0.08]"
        : "border-[#D97706]/45 bg-[#D97706]/[0.07]";

  const badgeClass =
    gate.decision === "PASS"
      ? "border-[#16A34A]/55 bg-[#16A34A]/15 text-[#86EFAC]"
      : gate.decision === "FAIL"
        ? "border-[#DC2626]/55 bg-[#DC2626]/15 text-[#FCA5A5]"
        : "border-[#D97706]/55 bg-[#D97706]/15 text-[#FCD34D]";

  return (
    <div className={`border border-solid p-4 ${tone}`}>
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="font-geist text-[13.5px] font-medium text-white">{gate.name}</p>
          <p className="mt-0.5 font-geist-mono text-[11px] text-white/45">
            Backend status: {gate.rawStatus}
          </p>
        </div>
        <span
          className={`inline-flex shrink-0 items-center border border-solid px-2 py-0.5 font-geist-mono text-[11px] font-semibold ${badgeClass}`}
        >
          {gate.decision}
        </span>
      </div>
      {(gate.measured !== undefined || gate.threshold !== undefined) && (
        <div className="mt-3 grid grid-cols-2 gap-2 border-t border-solid border-white/10 pt-2.5 font-geist-mono text-[12px]">
          <div>
            <span className="block text-[10.5px] text-white/45">Measured</span>
            <span className="tabular-nums text-white">{gate.measured ?? "—"}</span>
          </div>
          <div>
            <span className="block text-[10.5px] text-white/45">
              Threshold {gate.operator ? `(${gate.operator})` : ""}
            </span>
            <span className="tabular-nums text-white/80">{gate.threshold ?? "—"}</span>
          </div>
        </div>
      )}
      {gate.reason && (
        <p className="mt-2.5 font-geist text-[12.5px] leading-[18px] text-white/75">
          {gate.reason}
        </p>
      )}
    </div>
  );
};

export const VerificationChecklist = ({ checks }: { checks: VerificationCheckItem[] }) => {
  if (checks.length === 0) {
    return (
      <EmptyWorkspaceState
        title="No verification checks reported"
        description="The backend did not include itemized integrity or manifest verification checks for this candidate."
      />
    );
  }

  return (
    <div className="console-panel divide-y divide-white/10 border border-solid border-white/16">
      {checks.map((item, idx) => (
        <div key={`${item.name}-${idx}`} className="flex items-start gap-3 p-4">
          {item.status === "PASS" ? (
            <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-[#86EFAC]" aria-hidden="true" />
          ) : item.status === "FAIL" ? (
            <XCircle className="mt-0.5 size-4 shrink-0 text-[#FCA5A5]" aria-hidden="true" />
          ) : (
            <Clock className="mt-0.5 size-4 shrink-0 text-[#FCD34D]" aria-hidden="true" />
          )}
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-geist text-[13.5px] font-medium text-white">
                <ShieldCheck className="mr-1.5 inline size-3.5 text-cyan-300" aria-hidden="true" />
                {item.name}
              </span>
              <StatusIndicator value={item.rawStatus} />
            </div>
            {item.detail && (
              <p className="mt-1 font-geist-mono text-[12px] break-all text-white/60">
                {item.detail}
              </p>
            )}
          </div>
        </div>
      ))}
    </div>
  );
};
