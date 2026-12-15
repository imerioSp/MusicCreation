'use client'
import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'next/navigation'
import { ActionBar, type ProposalAction } from '@/components/ActionBar'
import { Shell } from '@/components/Shell'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'
import { StatusBadge } from '@/components/StatusBadge'
import { PlatformStatusList } from '@/components/PlatformStatusList'
import { FilterBar } from '@/components/ui/FilterBar'
import { ToastRegion, type ToastItem } from '@/components/ui/Toast'
import { itemSource, itemTitle, itemWhen } from '@/lib/preview'
import { statusInfo } from '@/lib/status'
import { humanError } from '@/lib/errors'
import { readSearchQuery } from '@/lib/global-search'
import type { SafeActionResult } from '@/components/SafeAction'

function bucket(status?: string | null): 'pending' | 'error' | 'ignored' | 'other' {
  const info = statusInfo(status)
  if (info.tone === 'error') return 'error'
  if (info.label.startsWith('Ignor') || info.label.startsWith('Rifiut')) return 'ignored'
  if (info.tone === 'pending') return 'pending'
  return 'other'
}

export default function SocialPage() {
  const searchParams = useSearchParams()
  const urlQuery = readSearchQuery(searchParams.toString())
  const [items, setItems] = useState<any[]>([])
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [toast, setToast] = useState<Omit<ToastItem, 'id'> | null>(null)
  const [filters, setFilters] = useState<string[]>([])

  const load = useCallback(async (cursor?: string) => {
    if (cursor) setLoadingMore(true)
    else setLoading(true)
    setErr('')
    const params = new URLSearchParams({ limit: '200' })
    if (urlQuery) params.set('q', urlQuery)
    if (cursor) params.set('cursor', cursor)
    const j = await fetch(`/api/gui/social/proposals?${params.toString()}`)
      .then((r) => r.json())
      .catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) {
      const list = j.data?.items || []
      setItems((previous) => (cursor ? [...previous, ...list] : list))
      setNextCursor(j.data?.next_cursor || null)
    } else {
      setErr(j.error || 'Errore')
      if (!cursor) setItems([])
    }
    setLoading(false)
    setLoadingMore(false)
  }, [urlQuery])

  useEffect(() => { void load() }, [load])
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(null), 4000); return () => clearTimeout(t) }, [toast])

  const visible = filters.length === 0 ? items : items.filter((item) => filters.includes(bucket(item.status)))
  const chips = [
    { id: 'pending', label: 'Da gestire', count: items.filter((item) => bucket(item.status) === 'pending').length },
    { id: 'error', label: 'Con errore', count: items.filter((item) => bucket(item.status) === 'error').length },
    { id: 'ignored', label: 'Ignorate', count: items.filter((item) => bucket(item.status) === 'ignored').length },
  ]

  async function act(id: string, action: ProposalAction, platforms?: string[]): Promise<SafeActionResult> {
    const path = action === 'approve' ? 'apply' : action === 'ignore' ? 'ignore' : action
    const init: RequestInit = { method: 'POST' }
    if (action === 'retry') { init.headers = { 'Content-Type': 'application/json' }; init.body = JSON.stringify({ platforms: platforms || [] }) }
    const j = await fetch(`/api/gui/social/proposals/${encodeURIComponent(id)}/${path}`, init).then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) {
      const msg = action === 'approve' ? 'Proposta approvata.' : action === 'ignore' ? 'Proposta ignorata.' : action === 'retry' ? 'Ripubblicazione richiesta.' : 'Proposta rimandata in approvazione.'
      setToast({ tone: 'success', message: msg })
      await load()
      return { ok: true }
    }
    return { ok: false, error: j.error || 'Errore' }
  }

  return (
    <Shell title="Social (SocialBot)">
      <ToastRegion toasts={toast ? [{ id: 'social', ...toast }] : []} onDismiss={() => setToast(null)} />
      {err && <ErrorBanner error={err} onRetry={() => load()} />}
      <FilterBar
        chips={chips}
        active={filters}
        onChange={setFilters}
        onReset={() => setFilters([])}
        resultCount={visible.length}
        label="Filtra proposte social per stato"
      />
      {loading && <SkeletonList />}
      {!loading && !err && items.length === 0 && <EmptyState>{urlQuery ? 'Nessuna proposta social corrisponde alla ricerca.' : 'Nessuna proposta social in coda.'}</EmptyState>}
      {!loading && !err && items.length > 0 && visible.length === 0 && (
        <EmptyState title="Nessun risultato" description="Nessuna proposta con questi filtri.">
          <button type="button" className="btn-secondary mt-3" onClick={() => setFilters([])}>
            Azzera filtri
          </button>
        </EmptyState>
      )}
      <div className="space-y-3">
        {visible.map((it: any) => (
          <article key={it.id} className="card">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0">
                <h2 className="break-words font-medium">{itemTitle(it)}</h2>
                <div className="mt-1 text-xs text-mc-text-3">
                  {itemSource(it) && <span>{itemSource(it)} · </span>}
                  {itemWhen(it) || 'data non disponibile'}
                </div>
              </div>
              <StatusBadge status={it.status} />
            </div>
            <PlatformStatusList item={it} />
            <div className="mt-3">
              <ActionBar item={it} kind="social" onRun={(action, platforms) => act(it.id, action, platforms)} onDone={(result) => { if (!result.ok) setToast({ tone: 'error', message: humanError(result.error).message }) }} />
            </div>
          </article>
        ))}
      </div>
      {nextCursor && !loading && (
        <div className="mt-4">
          <button type="button" className="btn-secondary w-full" disabled={loadingMore} onClick={() => void load(nextCursor)}>
            {loadingMore ? 'Caricamento…' : 'Carica altri'}
          </button>
        </div>
      )}
    </Shell>
  )
}
