'use client'
import { useEffect, useState } from 'react'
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
import type { SafeActionResult } from '@/components/SafeAction'

function bucket(status?: string | null): 'pending' | 'error' | 'ignored' | 'other' {
  const info = statusInfo(status)
  if (info.tone === 'error') return 'error'
  if (info.label.startsWith('Ignor') || info.label.startsWith('Rifiut')) return 'ignored'
  if (info.tone === 'pending') return 'pending'
  return 'other'
}

export default function SocialPage() {
  const [items, setItems] = useState<any[]>([])
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(true)
  const [toast, setToast] = useState<Omit<ToastItem, 'id'> | null>(null)
  const [filters, setFilters] = useState<string[]>([])

  async function load() {
    setLoading(true); setErr('')
    const j = await fetch('/api/gui/social/proposals').then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) setItems(j.data?.items || [])
    else setErr(j.error || 'Errore')
    setLoading(false)
  }
  useEffect(() => { load() }, [])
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
      {err && <ErrorBanner error={err} onRetry={load} />}
      <FilterBar
        chips={chips}
        active={filters}
        onChange={setFilters}
        onReset={() => setFilters([])}
        resultCount={visible.length}
        label="Filtra proposte social per stato"
      />
      {loading && <SkeletonList />}
      {!loading && !err && items.length === 0 && <EmptyState>Nessuna proposta social in coda.</EmptyState>}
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
                <div className="mt-1 text-xs text-slate-400">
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
    </Shell>
  )
}
