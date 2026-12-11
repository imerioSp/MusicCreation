'use client'
import { humanError } from '@/lib/errors'

export function ErrorBanner({ error, onRetry }: { error: string; onRetry?: () => void }) {
  const h = humanError(error)
  return (
    <div role="alert" className="mb-3 rounded-lg border border-rose-800 bg-rose-950/30 p-3 text-sm text-rose-300">
      <div>{h.message}</div>
      {h.detail && <div className="mt-1 text-xs text-rose-400">{h.detail}</div>}
      {onRetry && <button type="button" className="btn-secondary mt-2" onClick={onRetry}>Riprova</button>}
    </div>
  )
}

export function SkeletonList({ rows = 3 }: { rows?: number }) {
  return (
    <div className="space-y-3" aria-busy="true" aria-label="Caricamento in corso">
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="animate-pulse rounded-lg border border-slate-800 p-3">
          <div className="mb-2 h-4 w-3/4 rounded bg-slate-800"></div>
          <div className="h-3 w-1/2 rounded bg-slate-900"></div>
        </div>
      ))}
    </div>
  )
}

export function EmptyState({ children }: { children: React.ReactNode }) {
  return <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-4 text-sm text-slate-400">{children}</div>
}
