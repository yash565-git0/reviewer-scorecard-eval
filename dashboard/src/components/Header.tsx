import { AlertTriangle, Clock, GitPullRequest, Scale, ShieldAlert } from 'lucide-react';
import type { ScorecardResults } from '../types/results';
import { formatTimestamp } from '../lib/format';

interface HeaderProps {
  data: ScorecardResults;
}

export function Header({ data }: HeaderProps) {
  const judge = data.judge_agreement;
  const hasJudgeAgreement =
    judge &&
    typeof judge.overlap_count === 'number' &&
    judge.overlap_count > 0 &&
    typeof judge.agreement_pct === 'number';

  return (
    <header className="border-b border-white/[0.08] bg-[#0b0b0e]/90 backdrop-blur-md">
      <div className="mx-auto max-w-[1360px] px-4 py-5 sm:px-6 lg:px-8">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2.5">
              <span
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-white/10 bg-zinc-900 text-zinc-100"
                aria-hidden="true"
              >
                <ShieldAlert className="h-4 w-4 text-sky-400" strokeWidth={1.85} />
              </span>
              <h1 className="text-xl font-semibold tracking-[-0.025em] text-zinc-50 sm:text-2xl">
                The Reviewer Scorecard
              </h1>
              {data.is_mock && (
                <span
                  role="status"
                  className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/35 bg-amber-500/12 px-2.5 py-0.5 text-[11px] font-semibold tracking-wide text-amber-300 uppercase"
                >
                  <AlertTriangle className="h-3 w-3 shrink-0" strokeWidth={2} />
                  Mock Demo Data
                </span>
              )}
            </div>
            <p className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-zinc-400">
              <span>
                Multi-tenant FastAPI benchmark — CodeRabbit vs. Greptile vs. Diff-Only Baseline
              </span>
              {data.repo && (
                <span className="inline-flex items-center rounded border border-white/[0.08] bg-zinc-900/80 px-1.5 py-0.5 font-mono text-[11px] text-zinc-400 whitespace-nowrap">
                  {data.repo}
                </span>
              )}
            </p>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2 lg:justify-end">
            <span className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.08] bg-zinc-900/90 px-2.5 py-1.5 text-xs text-zinc-300 tabular">
              <GitPullRequest className="h-3.5 w-3.5 text-zinc-400" strokeWidth={1.8} />
              <span className="font-medium text-zinc-100">{data.total_prs}</span>
              <span className="text-zinc-500">{data.total_prs === 1 ? 'PR' : 'PRs'}</span>
              <span className="text-zinc-700" aria-hidden="true">
                ·
              </span>
              <span className="text-zinc-400">
                {data.buggy_prs} buggy / {data.control_prs} clean
              </span>
            </span>

            {hasJudgeAgreement && (
              <span
                title={
                  judge.judge_model
                    ? `LLM judge (${judge.judge_model}) vs. human spot-check labels`
                    : 'LLM judge vs. human spot-check labels'
                }
                className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/25 bg-emerald-500/[0.08] px-2.5 py-1.5 text-xs text-emerald-300 tabular"
              >
                <Scale className="h-3.5 w-3.5 shrink-0" strokeWidth={1.8} />
                <span>Judge Agreement</span>
                <span className="font-semibold text-emerald-200">
                  {judge.agreement_pct?.toFixed(1)}%
                </span>
                <span className="text-emerald-400/70">(n={judge.overlap_count})</span>
              </span>
            )}

            <span className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.08] bg-zinc-900/90 px-2.5 py-1.5 text-xs text-zinc-400 tabular">
              <Clock className="h-3.5 w-3.5 text-zinc-500" strokeWidth={1.8} />
              <time dateTime={data.generated_at}>{formatTimestamp(data.generated_at)}</time>
            </span>
          </div>
        </div>

        {data.is_mock && (
          <div className="mt-4 flex items-start gap-2.5 rounded-lg border border-amber-500/25 bg-amber-500/[0.07] px-3.5 py-2.5 text-xs leading-relaxed text-amber-200/90">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" strokeWidth={2} />
            <p>
              <strong className="font-semibold text-amber-200">Synthetic preview dataset:</strong>{' '}
              Showing illustrative mock benchmark results generated from the schema contract. Run
              the live evaluation harness to replace{' '}
              <code className="rounded bg-amber-500/15 px-1 py-0.5 font-mono text-[11px] text-amber-100">
                results.json
              </code>{' '}
              with audited GitHub PR reviews.
            </p>
          </div>
        )}
      </div>
    </header>
  );
}
