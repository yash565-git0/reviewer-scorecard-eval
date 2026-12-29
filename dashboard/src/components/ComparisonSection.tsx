import clsx from 'clsx';
import { useEffect, useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import type { DerivedKpis, MetricKey } from '../lib/metrics';
import {
  BUG_CLASS_LABELS,
  BUG_CLASS_ORDER,
  BUG_CLASS_SHORT,
  formatPct,
  formatReviewerLabel,
  getReviewerColor,
} from '../lib/format';
import type { ClassMetrics, ReviewerMetrics } from '../types/results';

interface ComparisonSectionProps {
  kpis: DerivedKpis;
  metricsMap: Record<string, ReviewerMetrics>;
}

const METRIC_OPTIONS: { key: MetricKey; label: string }[] = [
  { key: 'f1', label: 'F1' },
  { key: 'precision', label: 'Precision' },
  { key: 'recall', label: 'Recall' },
];

interface ChartRow {
  bugClassKey: string;
  label: string;
  fullLabel: string;
  totalPrs: number;
  [reviewerMetric: string]: string | number | ClassMetrics | undefined;
}

interface TooltipPayloadItem {
  dataKey?: string | number;
  value?: number;
  color?: string;
  payload?: ChartRow;
}

interface CustomTooltipProps {
  active?: boolean;
  payload?: TooltipPayloadItem[];
  metric: MetricKey;
}

function BenchmarkTooltip({ active, payload, metric }: CustomTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const row = payload[0]?.payload;
  if (!row) return null;

  const metricLabel =
    metric === 'f1' ? 'F1' : metric === 'precision' ? 'Precision' : 'Recall';

  return (
    <div className="min-w-[230px] rounded-lg border border-white/15 bg-[#121216]/95 p-3 shadow-2xl backdrop-blur-md">
      <div className="flex items-baseline justify-between gap-4 border-b border-white/[0.08] pb-2">
        <span className="text-xs font-semibold text-zinc-100">{row.fullLabel}</span>
        <span className="text-[11px] text-zinc-400 tabular">
          {row.totalPrs} {row.totalPrs === 1 ? 'PR' : 'PRs'}
        </span>
      </div>
      <div className="mt-2 space-y-2">
        {payload.map((entry) => {
          const reviewerKey = String(entry.dataKey ?? '');
          const classStats = row[`__stats_${reviewerKey}`] as ClassMetrics | undefined;
          const pct = typeof entry.value === 'number' ? `${entry.value.toFixed(1)}%` : '—';
          return (
            <div key={reviewerKey} className="space-y-0.5">
              <div className="flex items-center justify-between gap-4 text-xs">
                <span className="flex items-center gap-1.5 text-zinc-200">
                  <span
                    className="h-2 w-2 rounded-full shrink-0"
                    style={{ backgroundColor: entry.color }}
                  />
                  {formatReviewerLabel(reviewerKey)}
                </span>
                <span className="font-mono font-semibold text-zinc-50 tabular">
                  {metricLabel} {pct}
                </span>
              </div>
              {classStats && (
                <div className="pl-3.5 font-mono text-[11px] text-zinc-500 tabular">
                  TP {classStats.tp} · FP {classStats.fp} · FN {classStats.fn}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  });

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    const handler = (event: MediaQueryListEvent) => setReduced(event.matches);
    mq.addEventListener('change', handler);
    return () => mq.removeEventListener('change', handler);
  }, []);

  return reduced;
}

export function ComparisonSection({ kpis, metricsMap }: ComparisonSectionProps) {
  const [metric, setMetric] = useState<MetricKey>('f1');
  const prefersReducedMotion = usePrefersReducedMotion();
  const { reviewers, leaderboard } = kpis;

  const chartData = useMemo<ChartRow[]>(() => {
    return BUG_CLASS_ORDER.map((bugClass) => {
      let totalPrs = 0;
      const row: ChartRow = {
        bugClassKey: bugClass,
        label: BUG_CLASS_SHORT[bugClass],
        fullLabel: BUG_CLASS_LABELS[bugClass],
        totalPrs: 0,
      };
      reviewers.forEach((reviewer) => {
        const stats = metricsMap[reviewer]?.by_class?.[bugClass];
        if (stats) {
          totalPrs = Math.max(totalPrs, stats.total_prs);
          row[reviewer] = Number((stats[metric] * 100).toFixed(1));
          row[`__stats_${reviewer}`] = stats;
        } else {
          row[reviewer] = 0;
        }
      });
      row.totalPrs = totalPrs;
      return row;
    });
  }, [reviewers, metricsMap, metric]);

  return (
    <section
      aria-label="Reviewer performance comparison"
      className="grid grid-cols-1 gap-4 xl:grid-cols-12"
    >
      {/* Left: Grouped Bar Chart */}
      <div className="card-surface flex flex-col p-4 sm:p-5 xl:col-span-7">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-sm font-semibold tracking-tight text-zinc-100">
              Performance by Bug Class
            </h2>
            <p className="mt-0.5 text-xs text-zinc-500">
              Per-class {metric === 'f1' ? 'F1 score' : metric} across the four defect categories
            </p>
          </div>

          <div
            role="group"
            aria-label="Select chart metric"
            className="inline-flex w-fit items-center rounded-lg border border-white/[0.08] bg-zinc-950/70 p-0.5"
          >
            {METRIC_OPTIONS.map((opt) => {
              const active = metric === opt.key;
              return (
                <button
                  key={opt.key}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setMetric(opt.key)}
                  data-active={active}
                  className={clsx(
                    'press-btn tab-trigger rounded-md px-3 py-1 text-xs font-medium cursor-pointer',
                    active
                      ? 'bg-zinc-800 text-zinc-50 shadow-sm'
                      : 'text-zinc-400',
                  )}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>
        </div>

        {/* Fixed-height container eliminates chart CLS on mount and resize */}
        <div className="mt-4 h-[300px] w-full min-w-0">
          {reviewers.length === 0 ? (
            <div className="flex h-full items-center justify-center text-xs text-zinc-500">
              No reviewer data available.
            </div>
          ) : (
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={chartData}
                margin={{ top: 10, right: 12, left: -14, bottom: 0 }}
                barGap={4}
                barCategoryGap="24%"
              >
                <CartesianGrid
                  stroke="rgba(255,255,255,0.06)"
                  strokeDasharray="3 3"
                  vertical={false}
                />
                <XAxis
                  dataKey="label"
                  tick={{ fill: '#a1a1aa', fontSize: 12 }}
                  axisLine={{ stroke: 'rgba(255,255,255,0.1)' }}
                  tickLine={false}
                />
                <YAxis
                  domain={[0, 100]}
                  ticks={[0, 25, 50, 75, 100]}
                  tickFormatter={(v: number) => `${v}%`}
                  tick={{ fill: '#71717a', fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                />
                <Tooltip
                  cursor={{ fill: 'rgba(255,255,255,0.03)' }}
                  content={<BenchmarkTooltip metric={metric} />}
                />
                {reviewers.map((reviewer, index) => (
                  <Bar
                    key={reviewer}
                    dataKey={reviewer}
                    name={formatReviewerLabel(reviewer)}
                    fill={getReviewerColor(reviewer, index)}
                    radius={[4, 4, 0, 0]}
                    maxBarSize={28}
                    isAnimationActive={!prefersReducedMotion}
                    animationDuration={180}
                    animationEasing="ease-out"
                  />
                ))}
              </BarChart>
            </ResponsiveContainer>
          )}
        </div>

        {/* Clean inline legend */}
        <div className="mt-3 flex flex-wrap items-center justify-center gap-x-5 gap-y-2 border-t border-white/[0.06] pt-3">
          {reviewers.map((reviewer, index) => (
            <span
              key={reviewer}
              className="inline-flex items-center gap-1.5 text-xs text-zinc-300"
            >
              <span
                className="h-2.5 w-2.5 rounded-[3px] shrink-0"
                style={{ backgroundColor: getReviewerColor(reviewer, index) }}
                aria-hidden="true"
              />
              {formatReviewerLabel(reviewer)}
            </span>
          ))}
        </div>
      </div>

      {/* Right: Overall Reviewer Leaderboard Table */}
      <div className="card-surface flex flex-col p-4 sm:p-5 xl:col-span-5">
        <div className="flex items-start justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold tracking-tight text-zinc-100">
              Overall Leaderboard
            </h2>
            <p className="mt-0.5 text-xs text-zinc-500">
              Ranked by overall F1 score, tie-broken by lowest Control FPR
            </p>
          </div>
        </div>

        <div className="mt-4 -mx-4 overflow-x-auto sm:mx-0">
          <table className="w-full min-w-[460px] border-collapse text-left">
            <thead>
              <tr className="border-b border-white/[0.08] text-[11px] font-medium tracking-wide text-zinc-500 uppercase">
                <th className="py-2 pl-4 pr-2 sm:pl-0">Reviewer</th>
                <th className="px-2 py-2 text-right">Prec</th>
                <th className="px-2 py-2 text-right">Rec</th>
                <th className="px-2 py-2 text-right">F1</th>
                <th className="px-2 py-2 text-right">TP</th>
                <th className="px-2 py-2 text-right">FP</th>
                <th className="px-2 py-2 text-right">FN</th>
                <th className="py-2 pl-2 pr-4 text-right sm:pr-0">Ctrl FPR</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.05] text-xs tabular">
              {leaderboard.map((row, idx) => {
                const color = getReviewerColor(
                  row.reviewer_name,
                  reviewers.indexOf(row.reviewer_name),
                );
                const ignoredStyle = row.ignored_style ?? 0;
                return (
                  <tr
                    key={row.reviewer_name}
                    className="row-interactive transition-[background-color] duration-150"
                  >
                    <td className="py-3 pl-4 pr-2 sm:pl-0">
                      <div className="flex items-center gap-2">
                        <span className="w-4 text-[11px] font-mono text-zinc-500">
                          {idx + 1}.
                        </span>
                        <span
                          className="h-2 w-2 rounded-full shrink-0"
                          style={{ backgroundColor: color }}
                          aria-hidden="true"
                        />
                        <div className="min-w-0">
                          <div
                            title={formatReviewerLabel(row.reviewer_name)}
                            className="max-w-[140px] truncate font-medium text-zinc-100 whitespace-nowrap"
                          >
                            {formatReviewerLabel(row.reviewer_name)}
                          </div>
                          <div className="mt-1 h-1 w-20 overflow-hidden rounded-full bg-white/[0.06]">
                            <div
                              className="h-full rounded-full"
                              style={{
                                width: `${Math.max(2, Math.min(100, row.f1 * 100))}%`,
                                backgroundColor: color,
                              }}
                            />
                          </div>
                        </div>
                      </div>
                    </td>
                    <td className="px-2 py-3 text-right font-mono text-zinc-300">
                      {formatPct(row.precision, 0)}
                    </td>
                    <td className="px-2 py-3 text-right font-mono text-zinc-300">
                      {formatPct(row.recall, 0)}
                    </td>
                    <td className="px-2 py-3 text-right font-mono font-semibold text-zinc-50">
                      {formatPct(row.f1, 1)}
                    </td>
                    <td className="px-2 py-3 text-right font-mono text-emerald-300">
                      {row.tp}
                    </td>
                    <td className="px-2 py-3 text-right font-mono text-rose-300">
                      {row.fp}
                    </td>
                    <td className="px-2 py-3 text-right font-mono text-zinc-400">
                      {row.fn}
                    </td>
                    <td className="py-3 pl-2 pr-4 text-right font-mono sm:pr-0">
                      <span
                        className={clsx(
                          'font-medium',
                          row.control_fpr === 0
                            ? 'text-teal-300'
                            : row.control_fpr <= 0.2
                              ? 'text-amber-300'
                              : 'text-rose-300',
                        )}
                      >
                        {formatPct(row.control_fpr, 0)}
                      </span>
                      <div className="text-[10px] text-zinc-500">
                        {row.control_prs_flagged}/{row.control_prs_total}
                      </div>
                      {ignoredStyle > 0 && (
                        <div className="sr-only">{ignoredStyle} style comments ignored</div>
                      )}
                    </td>
                  </tr>
                );
              })}
              {leaderboard.length === 0 && (
                <tr>
                  <td colSpan={8} className="py-8 text-center text-xs text-zinc-500">
                    No reviewer summary metrics found.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        <div className="mt-auto pt-4 border-t border-white/[0.06] flex flex-wrap items-center justify-between gap-2 text-[11px] text-zinc-500">
          <span>
            Duplicate findings on the same PR are deduplicated to one TP per defect.
          </span>
          <span className="font-mono text-zinc-400">IGNORE_STYLE excluded from FP</span>
        </div>
      </div>
    </section>
  );
}
