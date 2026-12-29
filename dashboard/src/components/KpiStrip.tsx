import { Award, GitBranch, ShieldCheck, Target } from 'lucide-react';
import type { DerivedKpis } from '../lib/metrics';
import {
  BUG_CLASS_LABELS,
  formatPct,
  formatReviewerLabel,
  getReviewerColor,
} from '../lib/format';
import type { ScorecardResults } from '../types/results';

interface KpiStripProps {
  data: ScorecardResults;
  kpis: DerivedKpis;
}

export function KpiStrip({ data, kpis }: KpiStripProps) {
  const bestColor = kpis.bestF1
    ? getReviewerColor(kpis.bestF1.reviewer, kpis.reviewers.indexOf(kpis.bestF1.reviewer))
    : '#38bdf8';

  const cleanColor = kpis.cleanestSignal
    ? getReviewerColor(
        kpis.cleanestSignal.reviewer,
        kpis.reviewers.indexOf(kpis.cleanestSignal.reviewer),
      )
    : '#2dd4bf';

  return (
    <section aria-label="Executive benchmark summary" className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
      {/* 1. Best Overall F1 */}
      <article className="kpi-card card-surface flex flex-col justify-between p-4 sm:p-5">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-xs font-medium tracking-wide text-zinc-400 uppercase">
            Best Overall F1
          </h2>
          <Award className="h-4 w-4 text-zinc-500" strokeWidth={1.75} aria-hidden="true" />
        </div>
        <div className="mt-3">
          <p className="text-2xl font-semibold tracking-[-0.03em] text-zinc-50 sm:text-[28px] tabular">
            {kpis.bestF1 ? formatPct(kpis.bestF1.value) : '—'}
          </p>
          <p className="mt-1.5 flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-zinc-400">
            {kpis.bestF1 ? (
              <>
                <span
                  className="h-2 w-2 rounded-full shrink-0"
                  style={{ backgroundColor: bestColor }}
                  aria-hidden="true"
                />
                <span className="font-medium text-zinc-200 truncate max-w-[160px]">
                  {formatReviewerLabel(kpis.bestF1.reviewer)}
                </span>
                <span className="text-zinc-600">·</span>
                <span className="tabular whitespace-nowrap">
                  P {formatPct(kpis.bestF1.precision, 0)} / R {formatPct(kpis.bestF1.recall, 0)}
                </span>
              </>
            ) : (
              'No reviewer metrics available'
            )}
          </p>
        </div>
      </article>

      {/* 2. Total PRs */}
      <article className="kpi-card card-surface flex flex-col justify-between p-4 sm:p-5">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-xs font-medium tracking-wide text-zinc-400 uppercase">
            Evaluation Corpus
          </h2>
          <GitBranch className="h-4 w-4 text-zinc-500" strokeWidth={1.75} aria-hidden="true" />
        </div>
        <div className="mt-3">
          <p className="text-2xl font-semibold tracking-[-0.03em] text-zinc-50 sm:text-[28px] tabular">
            {data.total_prs}{' '}
            <span className="text-base font-normal text-zinc-500">
              {data.total_prs === 1 ? 'PR' : 'PRs'}
            </span>
          </p>
          <p className="mt-1.5 text-xs text-zinc-400 tabular">
            <span className="font-medium text-zinc-200">{data.buggy_prs}</span> buggy across 4
            classes <span className="text-zinc-600">·</span>{' '}
            <span className="font-medium text-teal-300">{data.control_prs}</span> clean{' '}
            {data.control_prs === 1 ? 'control' : 'controls'}
          </p>
        </div>
      </article>

      {/* 3. Hardest Bug Class */}
      <article className="kpi-card card-surface flex flex-col justify-between p-4 sm:p-5">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-xs font-medium tracking-wide text-zinc-400 uppercase">
            Hardest Bug Class
          </h2>
          <Target className="h-4 w-4 text-rose-400/80" strokeWidth={1.75} aria-hidden="true" />
        </div>
        <div className="mt-3">
          <p className="text-2xl font-semibold tracking-[-0.03em] text-zinc-50 sm:text-[28px] truncate">
            {kpis.hardestClass ? BUG_CLASS_LABELS[kpis.hardestClass.bugClass] : '—'}
          </p>
          <p className="mt-1.5 text-xs text-zinc-400 tabular">
            {kpis.hardestClass ? (
              <>
                Mean F1{' '}
                <span className="font-medium text-rose-300">
                  {formatPct(kpis.hardestClass.meanF1)}
                </span>{' '}
                <span className="text-zinc-600">·</span> Best {formatPct(kpis.hardestClass.maxF1)}
              </>
            ) : (
              'No per-class breakdown'
            )}
          </p>
        </div>
      </article>

      {/* 4. Cleanest Signal (Lowest Control FPR) */}
      <article className="kpi-card card-surface flex flex-col justify-between p-4 sm:p-5">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-xs font-medium tracking-wide text-zinc-400 uppercase">
            Cleanest Signal
          </h2>
          <ShieldCheck className="h-4 w-4 text-emerald-400/80" strokeWidth={1.75} aria-hidden="true" />
        </div>
        <div className="mt-3">
          <p className="text-2xl font-semibold tracking-[-0.03em] text-zinc-50 sm:text-[28px] tabular">
            {kpis.cleanestSignal ? formatPct(kpis.cleanestSignal.fpr) : '—'}
            <span className="ml-1.5 text-sm font-normal text-zinc-500">FPR</span>
          </p>
          <p className="mt-1.5 flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-zinc-400 tabular">
            {kpis.cleanestSignal ? (
              <>
                <span
                  className="h-2 w-2 rounded-full shrink-0"
                  style={{ backgroundColor: cleanColor }}
                  aria-hidden="true"
                />
                <span className="font-medium text-zinc-200 truncate max-w-[160px]">
                  {formatReviewerLabel(kpis.cleanestSignal.reviewer)}
                </span>
                <span className="text-zinc-600">·</span>
                <span className="whitespace-nowrap">
                  {kpis.cleanestSignal.flagged}/{kpis.cleanestSignal.total}{' '}
                  {kpis.cleanestSignal.total === 1 ? 'control' : 'controls'} flagged
                </span>
              </>
            ) : (
              'No control PR metrics'
            )}
          </p>
        </div>
      </article>
    </section>
  );
}
