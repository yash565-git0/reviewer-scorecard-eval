import type { BugClass, ReviewerMetrics, ScorecardResults } from '../types/results';
import { BUG_CLASS_ORDER } from './format';

export type MetricKey = 'f1' | 'precision' | 'recall';

export interface DerivedKpis {
  reviewers: string[];
  bestF1: {
    reviewer: string;
    value: number;
    precision: number;
    recall: number;
  } | null;
  hardestClass: {
    bugClass: Exclude<BugClass, 'none'>;
    meanF1: number;
    maxF1: number;
  } | null;
  cleanestSignal: {
    reviewer: string;
    fpr: number;
    flagged: number;
    total: number;
  } | null;
  leaderboard: ReviewerMetrics[];
}

export function deriveKpis(data: ScorecardResults): DerivedKpis {
  const metricsMap = data.reviewer_metrics ?? {};
  const declared = data.reviewers ?? [];
  const metricKeys = Object.keys(metricsMap);
  const reviewers = declared.length > 0 ? declared : metricKeys;

  const leaderboard = reviewers
    .map((name) => metricsMap[name])
    .filter((entry): entry is ReviewerMetrics => Boolean(entry))
    .sort((a, b) => {
      if (b.f1 !== a.f1) return b.f1 - a.f1;
      if (a.control_fpr !== b.control_fpr) return a.control_fpr - b.control_fpr;
      return b.precision - a.precision;
    });

  const best = leaderboard[0] ?? null;
  const bestF1 = best
    ? {
        reviewer: best.reviewer_name,
        value: best.f1,
        precision: best.precision,
        recall: best.recall,
      }
    : null;

  const classStats = BUG_CLASS_ORDER.map((bugClass) => {
    const values = leaderboard
      .map((r) => r.by_class?.[bugClass]?.f1)
      .filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
    if (values.length === 0) return null;
    const meanF1 = values.reduce((acc, v) => acc + v, 0) / values.length;
    const maxF1 = Math.max(...values);
    return { bugClass, meanF1, maxF1 };
  }).filter((x): x is { bugClass: Exclude<BugClass, 'none'>; meanF1: number; maxF1: number } => x !== null);

  classStats.sort((a, b) => a.meanF1 - b.meanF1);
  const hardestClass = classStats[0] ?? null;

  const byFpr = [...leaderboard].sort((a, b) => {
    if (a.control_fpr !== b.control_fpr) return a.control_fpr - b.control_fpr;
    return b.f1 - a.f1;
  });
  const cleanest = byFpr[0] ?? null;
  const cleanestSignal = cleanest
    ? {
        reviewer: cleanest.reviewer_name,
        fpr: cleanest.control_fpr,
        flagged: cleanest.control_prs_flagged,
        total: cleanest.control_prs_total,
      }
    : null;

  return {
    reviewers,
    bestF1,
    hardestClass,
    cleanestSignal,
    leaderboard,
  };
}
