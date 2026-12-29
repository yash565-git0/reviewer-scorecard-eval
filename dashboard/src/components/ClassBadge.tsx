import clsx from 'clsx';
import type { BugClass, Severity } from '../types/results';
import { BUG_CLASS_SHORT, SEVERITY_LABELS } from '../lib/format';

const CLASS_STYLES: Record<BugClass, string> = {
  injection: 'bg-sky-500/10 text-sky-300 border-sky-500/20',
  broken_auth: 'bg-violet-500/10 text-violet-300 border-violet-500/20',
  race: 'bg-amber-500/10 text-amber-300 border-amber-500/20',
  logic: 'bg-indigo-500/10 text-indigo-300 border-indigo-500/20',
  none: 'bg-zinc-500/10 text-zinc-400 border-zinc-500/20',
};

const SEVERITY_STYLES: Record<Severity, { dot: string; text: string }> = {
  critical: { dot: 'bg-rose-400', text: 'text-rose-300' },
  high: { dot: 'bg-amber-400', text: 'text-amber-300' },
  medium: { dot: 'bg-sky-400', text: 'text-sky-300' },
  low: { dot: 'bg-zinc-400', text: 'text-zinc-300' },
  none: { dot: 'bg-teal-400/70', text: 'text-zinc-500' },
};

export function BugClassBadge({ bugClass, className }: { bugClass: BugClass; className?: string }) {
  return (
    <span
      className={clsx(
        'inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-medium whitespace-nowrap',
        CLASS_STYLES[bugClass],
        className,
      )}
    >
      {BUG_CLASS_SHORT[bugClass]}
    </span>
  );
}

export function SeverityIndicator({
  severity,
  className,
}: {
  severity: Severity;
  className?: string;
}) {
  const style = SEVERITY_STYLES[severity];
  return (
    <span
      className={clsx(
        'inline-flex items-center gap-1.5 text-xs font-medium whitespace-nowrap',
        style.text,
        className,
      )}
    >
      <span className={clsx('h-1.5 w-1.5 rounded-full shrink-0', style.dot)} aria-hidden="true" />
      {SEVERITY_LABELS[severity]}
    </span>
  );
}
