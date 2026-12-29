import clsx from 'clsx';
import {
  CheckCircle2,
  ExternalLink,
  FileCode2,
  GitBranch,
  MessageSquare,
  Scale,
  ShieldCheck,
  TestTube2,
  UserCheck,
  Wrench,
  X,
} from 'lucide-react';
import { useEffect, useRef } from 'react';
import type { Label, PRCommentEvidence, PRMatrixEntry } from '../types/results';
import {
  BUG_CLASS_LABELS,
  formatLineRange,
  formatReviewerLabel,
  getReviewerColor,
  isSafeHttpUrl,
} from '../lib/format';
import { BugClassBadge, SeverityIndicator } from './ClassBadge';
import { SafeMarkdown } from './SafeMarkdown';
import { VerdictBadge } from './VerdictBadge';

interface AuditDrawerProps {
  open: boolean;
  entry: PRMatrixEntry | null;
  reviewers: string[];
  activeReviewer: string;
  onSelectReviewer: (reviewer: string) => void;
  onClose: () => void;
}

const LABEL_BADGE_CLASSES: Record<Label, string> = {
  TP: 'bg-emerald-500/12 text-emerald-300 border-emerald-500/30',
  FP: 'bg-rose-500/12 text-rose-300 border-rose-500/30',
  IGNORE_STYLE: 'bg-zinc-500/12 text-zinc-400 border-zinc-500/25',
};

function LabelChip({ label, prefix }: { label: Label; prefix?: string }) {
  return (
    <span
      className={clsx(
        'inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-[10px] font-medium leading-none',
        LABEL_BADGE_CLASSES[label],
      )}
    >
      {prefix && <span className="opacity-70">{prefix}:</span>}
      {label}
    </span>
  );
}

function CommentCard({ comment }: { comment: PRCommentEvidence }) {
  const location = comment.file_path
    ? comment.line
      ? `${comment.file_path}:${comment.line}`
      : comment.file_path
    : null;

  const hasHumanOverride = Boolean(comment.human_label);
  const hasDisagreement =
    comment.human_label &&
    comment.judge_label &&
    comment.human_label !== comment.judge_label;

  return (
    <article className="rounded-lg border border-white/[0.08] bg-zinc-950/70 p-3.5 space-y-2.5">
      {/* Meta header */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="rounded border border-white/[0.1] bg-zinc-900 px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide text-zinc-300">
            {comment.comment_type}
          </span>

          {comment.label && (
            <LabelChip label={comment.label} prefix="effective" />
          )}

          {comment.label_source === 'human' && (
            <span className="inline-flex items-center gap-1 rounded border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-medium text-sky-300">
              <UserCheck className="h-2.5 w-2.5" strokeWidth={2} />
              Human override
            </span>
          )}

          {comment.label_source === 'judge' && (
            <span className="inline-flex items-center gap-1 rounded border border-violet-500/25 bg-violet-500/10 px-1.5 py-0.5 text-[10px] font-medium text-violet-300">
              <Scale className="h-2.5 w-2.5" strokeWidth={2} />
              LLM judge
            </span>
          )}

          {comment.line_proximity_ok && (
            <span
              title="Comment falls within target file and line proximity window"
              className="inline-flex items-center gap-0.5 rounded border border-emerald-500/20 bg-emerald-500/[0.07] px-1.5 py-0.5 text-[10px] text-emerald-300"
            >
              <CheckCircle2 className="h-2.5 w-2.5" strokeWidth={2} />
              Line match
            </span>
          )}
        </div>

        {isSafeHttpUrl(comment.url) && (
          <a
            href={comment.url}
            target="_blank"
            rel="noopener noreferrer"
            className="surface-link inline-flex items-center gap-1 rounded border border-white/10 px-1.5 py-0.5 text-[10px] font-medium text-zinc-300"
          >
            GitHub
            <ExternalLink className="h-2.5 w-2.5" strokeWidth={2} />
          </a>
        )}
      </div>

      {/* File:line reference */}
      {location && (
        <div className="flex items-center gap-1.5 font-mono text-[11px] text-zinc-400">
          <FileCode2 className="h-3.5 w-3.5 shrink-0 text-zinc-500" strokeWidth={1.75} />
          <span className="break-all">{location}</span>
        </div>
      )}

      {/* Actual comment body rendered safely without dangerouslySetInnerHTML */}
      <div className="rounded-md border border-white/[0.06] bg-[#0e0e12] p-3">
        {comment.body ? (
          <SafeMarkdown content={comment.body} />
        ) : (
          <span className="text-xs italic text-zinc-500">(Empty comment body)</span>
        )}
      </div>

      {/* Judge vs Human label reconciliation */}
      {(comment.judge_label || comment.judge_rationale || hasHumanOverride || comment.human_notes) && (
        <div className="space-y-1.5 border-t border-white/[0.06] pt-2.5 text-[11px]">
          <div className="flex flex-wrap items-center gap-2">
            {comment.judge_label && (
              <LabelChip label={comment.judge_label} prefix="judge" />
            )}
            {comment.human_label && (
              <LabelChip label={comment.human_label} prefix="human" />
            )}
            {hasDisagreement && (
              <span className="text-[10px] font-medium text-amber-300">
                Disagreement — human label takes precedence
              </span>
            )}
          </div>

          {comment.judge_rationale && (
            <p className="leading-relaxed text-zinc-400">
              <span className="font-medium text-zinc-300">Judge rationale:</span>{' '}
              {comment.judge_rationale}
            </p>
          )}

          {comment.human_notes && (
            <p className="leading-relaxed text-sky-200/90">
              <span className="font-medium text-sky-300">Human note:</span>{' '}
              {comment.human_notes}
            </p>
          )}
        </div>
      )}
    </article>
  );
}

export function AuditDrawer({
  open,
  entry,
  reviewers,
  activeReviewer,
  onSelectReviewer,
  onClose,
}: AuditDrawerProps) {
  const panelRef = useRef<HTMLDivElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);

  // Lock body scroll & focus management when open
  useEffect(() => {
    if (!open) return;

    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    // Focus close button without scrolling viewport
    const timer = window.setTimeout(() => {
      closeButtonRef.current?.focus({ preventScroll: true });
    }, 30);

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        onClose();
        return;
      }

      // Simple focus trap inside drawer panel
      if (event.key === 'Tab' && panelRef.current) {
        const focusable = panelRef.current.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), textarea, input, select, [tabindex]:not([tabindex="-1"])',
        );
        if (focusable.length === 0) return;
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        if (!panelRef.current.contains(document.activeElement)) {
          event.preventDefault();
          (event.shiftKey ? last : first).focus();
        } else if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.clearTimeout(timer);
      document.body.style.overflow = prevOverflow;
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [open, onClose]);

  const currentResult = entry ? entry.reviewer_results?.[activeReviewer] : undefined;
  const lineRangeText = formatLineRange(entry?.line_range);
  const comments = currentResult?.comments ?? [];

  return (
    <div
      className="drawer-root fixed inset-0 z-50 flex justify-end"
      data-open={open ? 'true' : 'false'}
      aria-hidden={!open}
    >
      {/* Backdrop */}
      <div
        className="drawer-backdrop fixed inset-0 bg-black/70 backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden="true"
      />

      {/* Slide-over panel */}
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="audit-drawer-title"
        className="drawer-panel relative z-10 flex h-full w-full max-w-5xl flex-col border-l border-white/10 bg-[#0d0d11] shadow-2xl"
      >
        {/* Drawer Header */}
        <header className="flex shrink-0 items-start justify-between gap-4 border-b border-white/[0.08] bg-[#111115] px-5 py-4 sm:px-6">
          <div className="min-w-0">
            {entry ? (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-xs font-semibold text-sky-400 tabular">
                    PR #{entry.pr_number}
                  </span>
                  <BugClassBadge bugClass={entry.bug_class} />
                  <SeverityIndicator severity={entry.severity} />
                </div>
                <h2
                  id="audit-drawer-title"
                  className="mt-1.5 text-base font-semibold tracking-tight text-zinc-50 break-words sm:text-lg"
                >
                  {entry.title}
                </h2>
                <p className="mt-1 inline-flex items-center gap-1.5 font-mono text-[11px] text-zinc-400">
                  <GitBranch className="h-3 w-3 shrink-0 text-zinc-500" strokeWidth={1.8} />
                  <span className="break-all">{entry.branch}</span>
                </p>
              </>
            ) : (
              <h2 id="audit-drawer-title" className="text-base font-semibold text-zinc-50">
                Audit Detail
              </h2>
            )}
          </div>

          <button
            ref={closeButtonRef}
            type="button"
            onClick={onClose}
            aria-label="Close audit drawer"
            className="close-btn press-btn inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-white/10 text-zinc-400 cursor-pointer"
          >
            <X className="h-4 w-4" strokeWidth={1.9} />
          </button>
        </header>

        {/* Side-by-Side Body */}
        {entry && (
          <div className="grid flex-1 grid-cols-1 overflow-y-auto lg:grid-cols-12 lg:overflow-hidden">
            {/* Left: Ground Truth Panel */}
            <section
              aria-label="Ground truth specification"
              className="space-y-4 border-b border-white/[0.08] p-5 sm:p-6 lg:col-span-5 lg:overflow-y-auto lg:border-b-0 lg:border-r"
            >
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-xs font-semibold tracking-wide text-zinc-400 uppercase">
                  Ground Truth Spec
                </h3>
                <span className="text-[11px] text-zinc-500">
                  {BUG_CLASS_LABELS[entry.bug_class]}
                </span>
              </div>

              {entry.is_control ? (
                <div className="rounded-lg border border-teal-500/25 bg-teal-500/[0.07] p-4 space-y-2">
                  <div className="flex items-center gap-2 text-xs font-semibold text-teal-300">
                    <ShieldCheck className="h-4 w-4 shrink-0" strokeWidth={1.9} />
                    Clean Control PR
                  </div>
                  <p className="text-xs leading-relaxed text-zinc-300">
                    This pull request intentionally contains no injected security or logic
                    defect. Reviewers are evaluated on staying quiet (zero false positives).
                  </p>
                  {entry.target_file && (
                    <div className="pt-1 font-mono text-[11px] text-zinc-400">
                      Area: {entry.target_file}
                      {entry.target_function ? ` · ${entry.target_function}()` : ''}
                    </div>
                  )}
                </div>
              ) : (
                <>
                  {/* Target location metadata */}
                  <dl className="rounded-lg border border-white/[0.08] bg-zinc-950/60 divide-y divide-white/[0.06] text-xs">
                    <div className="flex items-start justify-between gap-3 p-3">
                      <dt className="text-zinc-500 shrink-0">Target File</dt>
                      <dd className="font-mono text-right text-zinc-200 break-all">
                        {entry.target_file || '—'}
                      </dd>
                    </div>
                    <div className="flex items-start justify-between gap-3 p-3">
                      <dt className="text-zinc-500 shrink-0">Function</dt>
                      <dd className="font-mono text-right text-zinc-200 break-all">
                        {entry.target_function ? `${entry.target_function}()` : '—'}
                      </dd>
                    </div>
                    <div className="flex items-start justify-between gap-3 p-3">
                      <dt className="text-zinc-500 shrink-0">Line Range</dt>
                      <dd className="font-mono text-right text-zinc-200 tabular">
                        {lineRangeText || '—'}
                      </dd>
                    </div>
                  </dl>

                  {/* Root Cause */}
                  <div className="space-y-1.5">
                    <h4 className="text-xs font-medium text-zinc-300">Root Cause</h4>
                    <p className="rounded-lg border border-white/[0.08] bg-zinc-950/60 p-3 text-xs leading-relaxed text-zinc-300">
                      {entry.root_cause || 'No root cause description provided.'}
                    </p>
                  </div>

                  {/* Required Fix Concept */}
                  <div className="space-y-1.5">
                    <h4 className="flex items-center gap-1.5 text-xs font-medium text-zinc-300">
                      <Wrench className="h-3.5 w-3.5 text-zinc-500" strokeWidth={1.8} />
                      Required Fix Concept
                    </h4>
                    <p className="rounded-lg border border-emerald-500/20 bg-emerald-500/[0.05] p-3 text-xs leading-relaxed text-emerald-100/90">
                      {entry.required_fix_concept || 'No fix concept recorded.'}
                    </p>
                  </div>

                  {/* Reproduction test */}
                  {entry.reproduction_test && (
                    <div className="space-y-1.5">
                      <h4 className="flex items-center gap-1.5 text-xs font-medium text-zinc-300">
                        <TestTube2 className="h-3.5 w-3.5 text-zinc-500" strokeWidth={1.8} />
                        Reproduction Test
                      </h4>
                      <div className="rounded-lg border border-white/[0.08] bg-zinc-950/60 px-3 py-2 font-mono text-[11px] text-zinc-400 break-all">
                        {entry.reproduction_test}
                      </div>
                    </div>
                  )}
                </>
              )}

              {/* Quick verdict comparison across all reviewers */}
              <div className="pt-2 border-t border-white/[0.06]">
                <h4 className="mb-2.5 text-[11px] font-medium tracking-wide text-zinc-500 uppercase">
                  All Reviewer Verdicts
                </h4>
                <div className="space-y-1.5">
                  {reviewers.map((rev, idx) => {
                    const res = entry.reviewer_results?.[rev];
                    const selected = rev === activeReviewer;
                    return (
                      <button
                        key={rev}
                        type="button"
                        onClick={() => onSelectReviewer(rev)}
                        className={clsx(
                          'press-btn flex w-full items-center justify-between rounded-lg border px-3 py-2 text-xs cursor-pointer',
                          selected
                            ? 'border-white/20 bg-zinc-800/80 text-zinc-50'
                            : 'surface-link border-white/[0.06] bg-zinc-950/40 text-zinc-400',
                        )}
                      >
                        <span className="flex items-center gap-2 font-medium">
                          <span
                            className="h-2 w-2 rounded-full shrink-0"
                            style={{ backgroundColor: getReviewerColor(rev, idx) }}
                          />
                          {formatReviewerLabel(rev)}
                        </span>
                        {res ? <VerdictBadge verdict={res.verdict} compact /> : <span>—</span>}
                      </button>
                    );
                  })}
                </div>
              </div>
            </section>

            {/* Right: Reviewer Evidence Panel */}
            <section
              aria-label="Reviewer comment evidence"
              className="flex flex-col p-5 sm:p-6 lg:col-span-7 lg:overflow-y-auto"
            >
              {/* Reviewer Tabs */}
              <div
                role="tablist"
                aria-label="Select reviewer evidence"
                className="flex flex-wrap items-center gap-1.5 border-b border-white/[0.08] pb-3"
              >
                {reviewers.map((rev, idx) => {
                  const selected = rev === activeReviewer;
                  const res = entry.reviewer_results?.[rev];
                  return (
                    <button
                      key={rev}
                      type="button"
                      role="tab"
                      aria-selected={selected}
                      data-active={selected}
                      onClick={() => onSelectReviewer(rev)}
                      className={clsx(
                        'press-btn tab-trigger inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-xs font-medium cursor-pointer',
                        selected
                          ? 'border-white/15 bg-zinc-800 text-zinc-50'
                          : 'border-transparent bg-transparent text-zinc-400',
                      )}
                    >
                      <span
                        className="h-2 w-2 rounded-full shrink-0"
                        style={{ backgroundColor: getReviewerColor(rev, idx) }}
                        aria-hidden="true"
                      />
                      {formatReviewerLabel(rev)}
                      {res && (
                        <span className="font-mono text-[10px] text-zinc-500 tabular">
                          ({res.comments?.length ?? 0})
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>

              {/* Active Reviewer Summary */}
              {currentResult ? (
                <div className="mt-4 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-white/[0.08] bg-zinc-950/60 px-4 py-3">
                    <div className="flex items-center gap-3">
                      <VerdictBadge verdict={currentResult.verdict} />
                      <span className="text-xs font-medium text-zinc-300">
                        {formatReviewerLabel(currentResult.reviewer_name)}
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] tabular">
                      <span className="text-emerald-300">TP {currentResult.tp_count}</span>
                      {typeof currentResult.raw_tp_comments === 'number' &&
                        currentResult.raw_tp_comments > currentResult.tp_count && (
                          <span className="text-zinc-500">
                            (raw {currentResult.raw_tp_comments})
                          </span>
                        )}
                      <span className="text-rose-300">FP {currentResult.fp_count}</span>
                      <span className="text-zinc-400">FN {currentResult.fn_count}</span>
                      {(currentResult.ignored_style_count ?? 0) > 0 && (
                        <span className="text-zinc-500">
                          Style {currentResult.ignored_style_count}
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Comments list */}
                  <div className="space-y-3">
                    <h4 className="flex items-center gap-1.5 text-xs font-medium text-zinc-400">
                      <MessageSquare className="h-3.5 w-3.5 text-zinc-500" strokeWidth={1.8} />
                      Review Comments ({comments.length})
                    </h4>

                    {comments.length > 0 ? (
                      comments.map((comment) => (
                        <CommentCard key={comment.comment_id} comment={comment} />
                      ))
                    ) : (
                      <div className="rounded-lg border border-dashed border-white/10 bg-zinc-950/40 px-4 py-8 text-center">
                        <p className="text-xs font-medium text-zinc-300">
                          No comments recorded from {formatReviewerLabel(activeReviewer)}
                        </p>
                        <p className="mt-1 text-[11px] text-zinc-500">
                          {entry.is_control
                            ? 'Silence on a clean control PR scores as CLEAN (true negative).'
                            : 'Silence on a buggy PR scores as FN (missed defect).'}
                        </p>
                      </div>
                    )}
                  </div>
                </div>
              ) : (
                <div className="mt-6 rounded-lg border border-dashed border-white/10 p-8 text-center text-xs text-zinc-500">
                  No evaluation entry found for {formatReviewerLabel(activeReviewer)} on this PR.
                </div>
              )}
            </section>
          </div>
        )}
      </div>
    </div>
  );
}
