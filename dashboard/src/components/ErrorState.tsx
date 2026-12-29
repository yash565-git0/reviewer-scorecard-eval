import { AlertCircle, RefreshCw } from 'lucide-react';

interface ErrorStateProps {
  message: string;
  onRetry: () => void;
}

export function ErrorState({ message, onRetry }: ErrorStateProps) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-[#09090b] px-4 py-12">
      <div className="card-surface w-full max-w-lg p-6 sm:p-8" role="alert">
        <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-rose-500/30 bg-rose-500/10 text-rose-300">
          <AlertCircle className="h-5 w-5" strokeWidth={1.8} />
        </div>
        <h1 className="mt-4 text-lg font-semibold tracking-tight text-zinc-50">
          Could not load scorecard data
        </h1>
        <p className="mt-2 text-sm leading-relaxed text-zinc-400">
          The dashboard attempted to fetch{' '}
          <code className="rounded bg-zinc-800 px-1.5 py-0.5 font-mono text-xs text-zinc-200">
            ./results.json
          </code>{' '}
          and received an error:
        </p>
        <p className="mt-3 rounded-lg border border-white/[0.08] bg-zinc-950/70 px-3 py-2 font-mono text-xs text-rose-300 break-words">
          {message}
        </p>
        <p className="mt-4 text-xs leading-relaxed text-zinc-500">
          Generate a dataset by running the mock fixture script or evaluation harness so{' '}
          <code className="font-mono text-zinc-400">dashboard/public/results.json</code> exists,
          then retry.
        </p>
        <button
          type="button"
          onClick={onRetry}
          className="press-btn mt-5 inline-flex items-center gap-2 rounded-lg border border-white/15 bg-zinc-100 px-4 py-2 text-sm font-medium text-zinc-950 cursor-pointer"
        >
          <RefreshCw className="h-3.5 w-3.5" strokeWidth={2} />
          Retry loading results
        </button>
      </div>
    </div>
  );
}
