import type { BugClass, Severity } from '../types/results';

export const BUG_CLASS_ORDER: Exclude<BugClass, 'none'>[] = [
  'injection',
  'broken_auth',
  'race',
  'logic',
];

export const BUG_CLASS_LABELS: Record<BugClass, string> = {
  injection: 'Injection',
  broken_auth: 'Broken Auth',
  race: 'Race Condition',
  logic: 'Logic Flaw',
  none: 'Control (Clean)',
};

export const BUG_CLASS_SHORT: Record<BugClass, string> = {
  injection: 'Injection',
  broken_auth: 'Auth',
  race: 'Race',
  logic: 'Logic',
  none: 'Control',
};

export const SEVERITY_LABELS: Record<Severity, string> = {
  critical: 'Critical',
  high: 'High',
  medium: 'Medium',
  low: 'Low',
  none: 'Clean',
};

export const SEVERITY_RANK: Record<Severity, number> = {
  critical: 4,
  high: 3,
  medium: 2,
  low: 1,
  none: 0,
};

const FALLBACK_COLORS = [
  '#38bdf8', // sky-400
  '#a78bfa', // violet-400
  '#fbbf24', // amber-400
  '#2dd4bf', // teal-400
  '#f472b6', // pink-400
  '#94a3b8', // slate-400
];

export function getReviewerColor(name: string, index = 0): string {
  const key = name.toLowerCase();
  if (key.includes('coderabbit') || key.includes('rabbit')) return '#38bdf8';
  if (key.includes('greptile')) return '#a78bfa';
  if (key.includes('baseline') || key.includes('diff')) return '#fbbf24';
  if (key.includes('copilot')) return '#2dd4bf';
  if (key.includes('bugbot') || key.includes('cursor')) return '#f472b6';
  return FALLBACK_COLORS[index % FALLBACK_COLORS.length];
}

export function formatReviewerLabel(name: string): string {
  const key = name.toLowerCase();
  if (key === 'coderabbit') return 'CodeRabbit';
  if (key === 'greptile') return 'Greptile';
  if (key === 'diff_only' || key === 'diff-only' || key === 'diff_only_baseline') {
    return 'Diff-Only';
  }
  if (key === 'baseline') return 'Baseline';
  return name
    .replace(/[_-]+/g, ' ')
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

export function formatPct(ratio: number, digits = 1): string {
  if (!Number.isFinite(ratio)) return '—';
  return `${(ratio * 100).toFixed(digits)}%`;
}

export function formatTimestamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat(undefined, {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date);
}

export function isSafeHttpUrl(url: string | null | undefined): url is string {
  if (!url) return false;
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'https:' || parsed.protocol === 'http:';
  } catch {
    return false;
  }
}

export function formatLineRange(range: [number, number] | null | undefined): string | null {
  if (!range || range.length !== 2) return null;
  const [start, end] = range;
  return start === end ? `L${start}` : `L${start}–L${end}`;
}
