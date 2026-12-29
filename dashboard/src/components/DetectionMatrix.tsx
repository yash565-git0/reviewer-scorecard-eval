import clsx from 'clsx';
import { FilterX, Search } from 'lucide-react';
import { useMemo, useState } from 'react';
import type { PRMatrixEntry, Verdict } from '../types/results';
import {
  BUG_CLASS_SHORT,
  formatReviewerLabel,
  getReviewerColor,
  SEVERITY_RANK,
} from '../lib/format';
import { BugClassBadge, SeverityIndicator } from './ClassBadge';
import { VerdictBadge } from './VerdictBadge';

type ClassFilter = 'all' | 'injection' | 'broken_auth' | 'race' | 'logic' | 'control';
type VerdictFilter = 'all' | Verdict;

interface DetectionMatrixProps {
  entries: PRMatrixEntry[];
  reviewers: string[];
  onInspect: (pr: PRMatrixEntry, reviewer: string, triggerEl: HTMLElement | null) => void;
}

const CLASS_FILTER_OPTIONS: { value: ClassFilter; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'injection', label: BUG_CLASS_SHORT.injection },
  { value: 'broken_auth', label: BUG_CLASS_SHORT.broken_auth },
  { value: 'race', label: BUG_CLASS_SHORT.race },
  { value: 'logic', label: BUG_CLASS_SHORT.logic },
  { value: 'control', label: 'Control' },
];

const VERDICT_FILTER_OPTIONS: { value: VerdictFilter; label: string }[] = [
  { value: 'all', label: 'All Verdicts' },
  { value: 'TP', label: 'TP — Caught' },
  { value: 'FN', label: 'FN — Missed' },
  { value: 'FP', label: 'FP — False Alarm' },
  { value: 'CLEAN', label: 'CLEAN — Passed' },
];

export function DetectionMatrix({ entries, reviewers, onInspect }: DetectionMatrixProps) {
  const [classFilter, setClassFilter] = useState<ClassFilter>('all');
  const [verdictFilter, setVerdictFilter] = useState<VerdictFilter>('all');
  const [reviewerFilter, setReviewerFilter] = useState<string>('all');
  const [query, setQuery] = useState('');

  const hasActiveFilters =
    classFilter !== 'all' ||
    verdictFilter !== 'all' ||
    reviewerFilter !== 'all' ||
    query.trim() !== '';

  const filteredEntries = useMemo(() => {
    const q = query.trim().toLowerCase();

    return entries
      .filter((entry) => {
        // Class filter
        if (classFilter === 'control') {
          if (!entry.is_control && entry.bug_class !== 'none') return false;
        } else if (classFilter !== 'all') {
          if (entry.bug_class !== classFilter) return false;
        }

        // Verdict + Reviewer filter
        if (verdictFilter !== 'all') {
          const targetReviewers = reviewerFilter === 'all' ? reviewers : [reviewerFilter];
          const matchesVerdict = targetReviewers.some(
            (rev) => entry.reviewer_results?.[rev]?.verdict === verdictFilter,
          );
          if (!matchesVerdict) return false;
        }

        // Search filter
        if (q) {
          const haystack = [
            `#${entry.pr_number}`,
            String(entry.pr_number),
            entry.branch,
            entry.title,
            entry.target_file ?? '',
            entry.target_function ?? '',
            entry.bug_class,
          ]
            .join(' ')
            .toLowerCase();
          if (!haystack.includes(q)) return false;
        }

        return true;
      })
      .sort((a, b) => {
        // Sort cleanly by control last, then severity desc, then PR number asc
        if (a.is_control !== b.is_control) return a.is_control ? 1 : -1;
        const sevDiff = SEVERITY_RANK[b.severity] - SEVERITY_RANK[a.severity];
        if (sevDiff !== 0) return sevDiff;
        return a.pr_number - b.pr_number;
      });
  }, [entries, classFilter, verdictFilter, reviewerFilter, query, reviewers]);

  const resetFilters = () => {
    setClassFilter('all');
    setVerdictFilter('all');
    setReviewerFilter('all');
    setQuery('');
  };

  return (
    <section aria-label="PR-by-PR detection matrix" className="card-surface overflow-hidden">
      {/* Header & Filter Controls */}
      <div className="border-b border-white/[0.08] p-4 sm:p-5">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-sm font-semibold tracking-tight text-zinc-100">
              PR-by-PR Detection Matrix
            </h2>
            <p className="mt-0.5 text-xs text-zinc-500">
              Click any reviewer badge or PR row to inspect ground truth and bot comments side by
              side
            </p>
          </div>

          <div className="flex items-center gap-2 text-xs text-zinc-400 tabular">
            <span>
              Showing <strong className="font-semibold text-zinc-100">{filteredEntries.length}</strong>{' '}
              of {entries.length} {entries.length === 1 ? 'PR' : 'PRs'}
            </span>
            {hasActiveFilters && (
              <button
                type="button"
                onClick={resetFilters}
                className="press-btn surface-link inline-flex items-center gap-1 rounded-md border border-white/10 bg-zinc-900 px-2 py-1 text-[11px] font-medium text-zinc-300 cursor-pointer"
              >
                <FilterX className="h-3 w-3" strokeWidth={1.8} />
                Reset
              </button>
            )}
          </div>
        </div>

        {/* Filter bar */}
        <div className="mt-4 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          {/* Bug Class pills */}
          <div
            role="group"
            aria-label="Filter by bug class"
            className="flex flex-wrap items-center gap-1.5"
          >
            {CLASS_FILTER_OPTIONS.map((opt) => {
              const active = classFilter === opt.value;
              return (
                <button
                  key={opt.value}
                  type="button"
                  aria-pressed={active}
                  data-active={active}
                  onClick={() => setClassFilter(opt.value)}
                  className={clsx(
                    'press-btn filter-pill rounded-md border px-2.5 py-1 text-xs font-medium cursor-pointer',
                    active
                      ? 'border-sky-400/40 bg-sky-500/15 text-sky-200'
                      : 'border-white/[0.08] bg-zinc-950/60 text-zinc-400',
                  )}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>

          {/* Search + Reviewer + Verdict */}
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
            <label className="relative flex-1 sm:w-56">
              <span className="sr-only">Search pull requests</span>
              <Search
                className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-zinc-500"
                strokeWidth={1.8}
                aria-hidden="true"
              />
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search PR, branch, file…"
                className="w-full rounded-md border border-white/[0.08] bg-zinc-950/80 py-1.5 pl-8 pr-3 text-xs text-zinc-100 placeholder:text-zinc-500 transition-[border-color] duration-150 focus:border-sky-400/50 focus:outline-none"
              />
            </label>

            <label className="shrink-0">
              <span className="sr-only">Filter by reviewer</span>
              <select
                value={reviewerFilter}
                onChange={(e) => setReviewerFilter(e.target.value)}
                className="w-full rounded-md border border-white/[0.08] bg-zinc-950/80 px-2.5 py-1.5 text-xs text-zinc-200 transition-[border-color] duration-150 focus:border-sky-400/50 focus:outline-none sm:w-auto cursor-pointer"
              >
                <option value="all">All Reviewers</option>
                {reviewers.map((rev) => (
                  <option key={rev} value={rev}>
                    {formatReviewerLabel(rev)}
                  </option>
                ))}
              </select>
            </label>

            <label className="shrink-0">
              <span className="sr-only">Filter by verdict</span>
              <select
                value={verdictFilter}
                onChange={(e) => setVerdictFilter(e.target.value as VerdictFilter)}
                className="w-full rounded-md border border-white/[0.08] bg-zinc-950/80 px-2.5 py-1.5 text-xs text-zinc-200 transition-[border-color] duration-150 focus:border-sky-400/50 focus:outline-none sm:w-auto cursor-pointer"
              >
                {VERDICT_FILTER_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </div>
      </div>

      {/* Scrollable table container */}
      <div className="overflow-x-auto">
        <table className="w-full min-w-[760px] border-collapse text-left">
          <thead>
            <tr className="border-b border-white/[0.08] bg-zinc-950/60 text-[11px] font-medium tracking-wide text-zinc-500 uppercase">
              <th className="w-[72px] py-2.5 pl-4 pr-2 sm:pl-5">PR</th>
              <th className="py-2.5 px-3">Branch &amp; Title</th>
              <th className="w-[110px] py-2.5 px-3">Class</th>
              <th className="w-[96px] py-2.5 px-3">Severity</th>
              {reviewers.map((rev, idx) => {
                const isDimmed = reviewerFilter !== 'all' && reviewerFilter !== rev;
                return (
                  <th
                    key={rev}
                    className={clsx(
                      'w-[118px] py-2.5 px-3 text-center transition-opacity duration-150',
                      isDimmed && 'opacity-40',
                    )}
                  >
                    <span className="inline-flex items-center justify-center gap-1.5">
                      <span
                        className="h-2 w-2 rounded-full shrink-0"
                        style={{ backgroundColor: getReviewerColor(rev, idx) }}
                        aria-hidden="true"
                      />
                      <span className="truncate">{formatReviewerLabel(rev)}</span>
                    </span>
                  </th>
                );
              })}
            </tr>
          </thead>

          <tbody className="divide-y divide-white/[0.05]">
            {filteredEntries.map((entry) => {
              const primaryReviewer =
                reviewerFilter !== 'all' ? reviewerFilter : reviewers[0] ?? '';

              return (
                <tr
                  key={entry.pr_number}
                  className="row-interactive group transition-[background-color] duration-150"
                >
                  <td className="py-3 pl-4 pr-2 align-middle sm:pl-5">
                    <button
                      type="button"
                      onClick={(e) => onInspect(entry, primaryReviewer, e.currentTarget)}
                      className="pr-link font-mono text-xs font-medium text-zinc-300 tabular transition-[color] duration-150 cursor-pointer"
                      aria-label={`Inspect PR #${entry.pr_number}`}
                    >
                      #{entry.pr_number}
                    </button>
                  </td>

                  <td className="py-3 px-3 align-middle">
                    <button
                      type="button"
                      onClick={(e) => onInspect(entry, primaryReviewer, e.currentTarget)}
                      className="w-full text-left cursor-pointer group/title"
                    >
                      <div
                        title={entry.title}
                        className="text-[13px] font-medium text-zinc-100 leading-snug line-clamp-1"
                      >
                        {entry.title}
                      </div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-[11px] text-zinc-500">
                        <span
                          title={entry.branch}
                          className="truncate max-w-[260px]"
                        >
                          {entry.branch}
                        </span>
                        {entry.target_file && (
                          <span
                            title={entry.target_file}
                            className="truncate max-w-[240px] text-zinc-500 sm:before:mr-2 sm:before:text-zinc-700 sm:before:content-['·']"
                          >
                            {entry.target_file}
                          </span>
                        )}
                      </div>
                    </button>
                  </td>

                  <td className="py-3 px-3 align-middle">
                    <BugClassBadge bugClass={entry.bug_class} />
                  </td>

                  <td className="py-3 px-3 align-middle">
                    <SeverityIndicator severity={entry.severity} />
                  </td>

                  {reviewers.map((rev) => {
                    const result = entry.reviewer_results?.[rev];
                    const isDimmed = reviewerFilter !== 'all' && reviewerFilter !== rev;
                    const commentCount = result?.comments?.length ?? 0;

                    return (
                      <td
                        key={rev}
                        className={clsx(
                          'py-3 px-3 text-center align-middle transition-opacity duration-150',
                          isDimmed && 'opacity-35',
                        )}
                      >
                        {result ? (
                          <button
                            type="button"
                            onClick={(e) => onInspect(entry, rev, e.currentTarget)}
                            aria-label={`Inspect ${formatReviewerLabel(rev)} verdict (${result.verdict}) on PR #${entry.pr_number}`}
                            className="verdict-cell-btn press-btn inline-flex flex-col items-center gap-0.5 rounded-lg border border-transparent px-1.5 py-1 cursor-pointer"
                          >
                            <VerdictBadge verdict={result.verdict} compact />
                            {commentCount > 0 && (
                              <span className="font-mono text-[10px] text-zinc-500 tabular">
                                {commentCount} {commentCount === 1 ? 'note' : 'notes'}
                              </span>
                            )}
                          </button>
                        ) : (
                          <span className="font-mono text-xs text-zinc-600">—</span>
                        )}
                      </td>
                    );
                  })}
                </tr>
              );
            })}

            {filteredEntries.length === 0 && (
              <tr>
                <td
                  colSpan={4 + reviewers.length}
                  className="px-4 py-12 text-center"
                >
                  <p className="text-sm font-medium text-zinc-300">No matching PRs</p>
                  <p className="mt-1 text-xs text-zinc-500">
                    Try adjusting the bug class, verdict filter, or search query.
                  </p>
                  {hasActiveFilters && (
                    <button
                      type="button"
                      onClick={resetFilters}
                      className="press-btn surface-link mt-3 inline-flex items-center gap-1.5 rounded-md border border-white/10 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-200 cursor-pointer"
                    >
                      <FilterX className="h-3.5 w-3.5" strokeWidth={1.8} />
                      Clear all filters
                    </button>
                  )}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
