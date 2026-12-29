import clsx from 'clsx';
import { AlertTriangle, CheckCircle2, ShieldCheck, XCircle } from 'lucide-react';
import type { Verdict } from '../types/results';

interface VerdictBadgeProps {
  verdict: Verdict;
  compact?: boolean;
  className?: string;
}

const VERDICT_CONFIG: Record<
  Verdict,
  {
    label: string;
    description: string;
    classes: string;
    Icon: typeof CheckCircle2;
  }
> = {
  TP: {
    label: 'TP',
    description: 'True Positive — defect caught',
    classes:
      'bg-emerald-500/12 text-emerald-300 border-emerald-500/30',
    Icon: CheckCircle2,
  },
  CLEAN: {
    label: 'CLEAN',
    description: 'Clean Pass — no false alarm on control PR',
    classes:
      'bg-teal-500/10 text-teal-300 border-teal-500/25',
    Icon: ShieldCheck,
  },
  FN: {
    label: 'FN',
    description: 'False Negative — defect missed',
    classes:
      'bg-rose-500/12 text-rose-300 border-rose-500/30',
    Icon: XCircle,
  },
  FP: {
    label: 'FP',
    description: 'False Positive — spurious flag',
    classes:
      'bg-rose-500/16 text-rose-200 border-rose-400/35',
    Icon: AlertTriangle,
  },
};

export function VerdictBadge({ verdict, compact = false, className }: VerdictBadgeProps) {
  const { label, description, classes, Icon } = VERDICT_CONFIG[verdict];

  return (
    <span
      title={description}
      aria-label={description}
      className={clsx(
        'inline-flex items-center gap-1 rounded-md border font-mono font-medium leading-none tracking-tight whitespace-nowrap tabular',
        compact ? 'px-2 py-1 text-[11px]' : 'px-2.5 py-1 text-xs',
        classes,
        className,
      )}
    >
      <Icon className={clsx('shrink-0', compact ? 'h-3 w-3' : 'h-3.5 w-3.5')} strokeWidth={1.9} />
      {label}
    </span>
  );
}
