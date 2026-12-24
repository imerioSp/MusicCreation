'use client'

import { useCallback, useEffect, useState } from 'react'
import { Shell } from '@/components/Shell'
import { StatusBadge } from '@/components/StatusBadge'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'
import { formatDateTime } from '@/lib/format'

export default function JobsPage() {
  const [items, setItems] = useState<any[]>([])
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(true)

  const load = useCallback(async () => {
    setLoading(true)
    setErr('')
    const j = await fetch('/api/gui/jobs')
      .then((r) => r.json())
      .catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) setItems(j.data?.items || [])
    else setErr(j.error || 'Errore')
    setLoading(false)
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  return (
    <Shell title="Lavori / Actions">
      {err && <ErrorBanner error={err} onRetry={() => void load()} />}
      {loading && <SkeletonList />}
      {!loading && !err && items.length === 0 && <EmptyState>Nessun job trovato.</EmptyState>}
      {items.length > 0 && (
        <div className="card">
          <div className="space-y-2">
            {items.map((run: any) => (
              <div key={run.id} className="flex flex-wrap items-center justify-between gap-3 border-b border-mc-border pb-2 text-sm last:border-0 last:pb-0">
                <div className="min-w-0">
                  <div className="font-medium">{run.name}</div>
                  <div className="text-xs text-mc-text-3">
                    {run.event} · {formatDateTime(run.created_at)}
                  </div>
                </div>
                <div className="flex items-center gap-3">
                  <StatusBadge status={run.conclusion || run.status} />
                  {run.html_url && (
                    <a href={run.html_url} target="_blank" rel="noreferrer" className="link-touch">
                      Apri
                    </a>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </Shell>
  )
}
