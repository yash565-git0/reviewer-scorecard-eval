export function DashboardSkeleton() {
  return (
    <div className="min-h-screen bg-[#09090b]" aria-busy="true" aria-label="Loading benchmark results">
      {/* Header skeleton */}
      <div className="border-b border-white/[0.08] bg-[#0b0b0e]/90">
        <div className="mx-auto max-w-[1360px] px-4 py-5 sm:px-6 lg:px-8">
          <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
            <div className="space-y-2.5">
              <div className="skeleton-block h-7 w-72" />
              <div className="skeleton-block h-4 w-96 max-w-full" />
            </div>
            <div className="flex gap-2">
              <div className="skeleton-block h-8 w-44" />
              <div className="skeleton-block h-8 w-36" />
            </div>
          </div>
        </div>
      </div>

      {/* Main skeleton matching exact layout heights for zero CLS */}
      <main className="mx-auto max-w-[1360px] space-y-6 px-4 py-6 sm:px-6 lg:px-8">
        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="card-surface h-[126px] p-5 flex flex-col justify-between">
              <div className="skeleton-block h-3.5 w-28" />
              <div className="space-y-2">
                <div className="skeleton-block h-7 w-24" />
                <div className="skeleton-block h-3.5 w-40" />
              </div>
            </div>
          ))}
        </div>

        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
          <div className="card-surface h-[404px] p-5 xl:col-span-7 flex flex-col gap-4">
            <div className="flex items-center justify-between">
              <div className="skeleton-block h-5 w-48" />
              <div className="skeleton-block h-8 w-52" />
            </div>
            <div className="skeleton-block h-[300px] w-full" />
          </div>
          <div className="card-surface h-[404px] p-5 xl:col-span-5 flex flex-col gap-4">
            <div className="skeleton-block h-5 w-40" />
            <div className="space-y-3 mt-2">
              {Array.from({ length: 4 }).map((_, i) => (
                <div key={i} className="skeleton-block h-12 w-full" />
              ))}
            </div>
          </div>
        </div>

        <div className="card-surface p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="skeleton-block h-5 w-56" />
            <div className="skeleton-block h-9 w-64" />
          </div>
          <div className="space-y-2">
            {Array.from({ length: 8 }).map((_, i) => (
              <div key={i} className="skeleton-block h-12 w-full" />
            ))}
          </div>
        </div>
      </main>
    </div>
  );
}
