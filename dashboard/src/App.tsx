import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AuditDrawer } from './components/AuditDrawer';
import { ComparisonSection } from './components/ComparisonSection';
import { DashboardSkeleton } from './components/DashboardSkeleton';
import { DetectionMatrix } from './components/DetectionMatrix';
import { ErrorState } from './components/ErrorState';
import { Header } from './components/Header';
import { KpiStrip } from './components/KpiStrip';
import { deriveKpis } from './lib/metrics';
import type { PRMatrixEntry, ScorecardResults } from './types/results';

const HIDDEN_REVIEWERS = new Set(['coderabbit']);

function filterVisibleReviewers(payload: ScorecardResults): ScorecardResults {
  const isVisible = (name: string) => !HIDDEN_REVIEWERS.has(name.toLowerCase());
  const reviewers = (payload.reviewers ?? []).filter(isVisible);
  const reviewer_metrics = Object.fromEntries(
    Object.entries(payload.reviewer_metrics ?? {}).filter(([name]) => isVisible(name)),
  );
  const pr_matrix = (payload.pr_matrix ?? []).map((entry) => ({
    ...entry,
    reviewer_results: Object.fromEntries(
      Object.entries(entry.reviewer_results ?? {}).filter(([name]) => isVisible(name)),
    ),
  }));
  return {
    ...payload,
    reviewers,
    reviewer_metrics,
    pr_matrix,
  };
}

function isValidResultsPayload(value: unknown): value is ScorecardResults {
  if (!value || typeof value !== 'object') return false;
  const candidate = value as Partial<ScorecardResults>;
  return (
    typeof candidate.generated_at === 'string' &&
    typeof candidate.total_prs === 'number' &&
    typeof candidate.buggy_prs === 'number' &&
    typeof candidate.control_prs === 'number'
  );
}

export default function App() {
  const [data, setData] = useState<ScorecardResults | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [fetchNonce, setFetchNonce] = useState(0);

  // Audit drawer state
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [selectedPr, setSelectedPr] = useState<PRMatrixEntry | null>(null);
  const [selectedReviewer, setSelectedReviewer] = useState<string>('');
  const triggerRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    const controller = new AbortController();

    async function loadResults() {
      setLoading(true);
      setError(null);
      try {
        const res = await fetch('./results.json', {
          signal: controller.signal,
          cache: 'no-store',
        });
        if (!res.ok) {
          throw new Error(`HTTP ${res.status} ${res.statusText} while fetching ./results.json`);
        }
        const json: unknown = await res.json();
        if (!isValidResultsPayload(json)) {
          throw new Error('results.json does not match the expected ScorecardResults schema.');
        }
        setData(filterVisibleReviewers(json));
      } catch (err) {
        if (controller.signal.aborted) return;
        const msg = err instanceof Error ? err.message : 'Unknown error loading benchmark data.';
        setError(msg);
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      }
    }

    void loadResults();
    return () => controller.abort();
  }, [fetchNonce]);

  const kpis = useMemo(() => (data ? deriveKpis(data) : null), [data]);

  const handleInspect = useCallback(
    (pr: PRMatrixEntry, reviewer: string, triggerEl: HTMLElement | null) => {
      triggerRef.current = triggerEl;
      setSelectedPr(pr);
      setSelectedReviewer(reviewer || kpis?.reviewers[0] || '');
      setDrawerOpen(true);
    },
    [kpis],
  );

  const handleCloseDrawer = useCallback(() => {
    setDrawerOpen(false);
    // Restore focus cleanly to the button that opened the drawer
    const el = triggerRef.current;
    if (el && typeof el.focus === 'function') {
      window.setTimeout(() => {
        el.focus({ preventScroll: true });
      }, 20);
    }
  }, []);

  if (loading) {
    return <DashboardSkeleton />;
  }

  if (error || !data || !kpis) {
    return (
      <ErrorState
        message={error ?? 'No scorecard results payload returned.'}
        onRetry={() => setFetchNonce((n) => n + 1)}
      />
    );
  }

  const metricsMap = data.reviewer_metrics ?? {};
  const prMatrix = data.pr_matrix ?? [];

  return (
    <div className="min-h-screen bg-[#09090b] text-zinc-100">
      <Header data={data} />

      <main className="mx-auto max-w-[1360px] space-y-6 px-4 py-6 sm:px-6 lg:px-8">
        <KpiStrip data={data} kpis={kpis} />

        <ComparisonSection kpis={kpis} metricsMap={metricsMap} />

        <DetectionMatrix
          entries={prMatrix}
          reviewers={kpis.reviewers}
          onInspect={handleInspect}
        />

        <footer className="flex flex-col items-start justify-between gap-2 border-t border-white/[0.06] pt-5 pb-4 text-xs text-zinc-500 sm:flex-row sm:items-center">
          <p>
            The Reviewer Scorecard — reproducible AI code review benchmark
            {data.schema_version && (
              <span className="ml-2 font-mono text-[11px] text-zinc-600">
                schema v{data.schema_version}
              </span>
            )}
          </p>
          <p className="font-mono text-[11px] text-zinc-600">
            Data source: ./results.json
            {data.is_mock ? ' (mock)' : ' (live)'}
          </p>
        </footer>
      </main>

      <AuditDrawer
        open={drawerOpen}
        entry={selectedPr}
        reviewers={kpis.reviewers}
        activeReviewer={selectedReviewer}
        onSelectReviewer={setSelectedReviewer}
        onClose={handleCloseDrawer}
      />
    </div>
  );
}
