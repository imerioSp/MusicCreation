'use client'
import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'next/navigation'
import { ActionBar, type ProposalAction } from '@/components/ActionBar'
import { SafeAction, type SafeActionResult } from '@/components/SafeAction'
import { Shell } from '@/components/Shell'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'
import { StatusBadge } from '@/components/StatusBadge'
import { Tabs } from '@/components/ui/Tabs'
import { ToastRegion, type ToastItem } from '@/components/ui/Toast'
import { itemSource, itemTitle, itemWhen } from '@/lib/preview'
import { humanError } from '@/lib/errors'
import { readSearchQuery } from '@/lib/global-search'

const kinds = [['audit', 'Audit'], ['schedule', 'Schedule'], ['playlist', 'Playlist']] as const
type Kind = (typeof kinds)[number][0]

export default function YouTubePage() {
  const searchParams = useSearchParams()
  const urlQuery = readSearchQuery(searchParams.toString())
  const [kind, setKind] = useState<Kind>('audit')
  const [items, setItems] = useState<any[]>([])
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [toast, setToast] = useState<Omit<ToastItem, 'id'> | null>(null)

  const load = useCallback(async (k: Kind, cursor?: string) => {
    if (cursor) setLoadingMore(true)
    else setLoading(true)
    setErr('')
    const params = new URLSearchParams({ type: k, limit: '200' })
    if (urlQuery) params.set('q', urlQuery)
    if (cursor) params.set('cursor', cursor)
    const j = await fetch(`/api/gui/youtube/proposals?${params.toString()}`)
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

  useEffect(() => {
    setItems([])
    setNextCursor(null)
    void load(kind)
  }, [kind, load])
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(null), 4000); return () => clearTimeout(t) }, [toast])

  async function act(id: string, action: ProposalAction, platforms?: string[]): Promise<SafeActionResult> {
    const path = action === 'approve' ? 'apply' : action === 'ignore' ? 'ignore' : action
    const init: RequestInit = { method: 'POST' }
    if (action === 'retry') { init.headers = { 'Content-Type': 'application/json' }; init.body = JSON.stringify({ platforms: platforms || [] }) }
    const j = await fetch(`/api/gui/youtube/proposals/${encodeURIComponent(id)}/${path}?type=${kind}`, init).then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) {
      const msg = action === 'approve' ? 'Proposta approvata.' : action === 'ignore' ? 'Proposta ignorata.' : action === 'retry' ? 'Ripubblicazione richiesta.' : 'Proposta rimandata in approvazione.'
      setToast({ tone: 'success', message: msg })
      await load(kind)
      return { ok: true }
    }
    return { ok: false, error: j.error || 'Errore' }
  }

  async function runAudit(): Promise<SafeActionResult> {
    const j = await fetch('/api/gui/youtube/audit/run', { method: 'POST' }).then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) { setToast({ tone: 'success', message: 'Audit avviato.' }); return { ok: true } }
    return { ok: false, error: j.error || 'Errore' }
  }

  return (
    <Shell title="YouTube (audit/schedule/playlist)">
      <ToastRegion toasts={toast ? [{ id: 'youtube', ...toast }] : []} onDismiss={() => setToast(null)} />
      {err && <ErrorBanner error={err} onRetry={() => load(kind)} />}
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <Tabs
          label="Tipo di proposta YouTube"
          tabs={kinds.map(([k, label]) => ({ id: k, label }))}
          active={kind}
          onChange={(id) => setKind(id as Kind)}
          panelId="youtube-panel"
        />
        <div className="ml-auto">
          <SafeAction
            label="Esegui audit"
            confirmTitle="Eseguire l’audit YouTube?"
            confirmLabel="Avvia audit"
            variant="secondary"
            preview={<p className="text-sm">L’audit analizza i video e crea nuove proposte. Non pubblica nulla: le proposte andranno approvate una per una.</p>}
            onRun={runAudit}
            onDone={(result) => { if (result.ok) void load(kind); else setToast({ tone: 'error', message: humanError(result.error).message }) }}
          />
        </div>
      </div>
      <div id="youtube-panel" role="tabpanel" aria-labelledby={`tab-${kind}`} tabIndex={0} aria-busy={loading || undefined}>
        {loading && <SkeletonList />}
        {!loading && !err && items.length === 0 && <EmptyState>{urlQuery ? 'Nessuna proposta corrisponde alla ricerca.' : 'Nessuna proposta per questo tipo.'}</EmptyState>}
        <div className="space-y-3">
          {items.map((it: any) => (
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
              <div className="mt-3">
                <ActionBar item={it} kind="youtube" onRun={(action, platforms) => act(it.id, action, platforms)} onDone={(result) => { if (!result.ok) setToast({ tone: 'error', message: humanError(result.error).message }) }} />
              </div>
            </article>
          ))}
        </div>
        {nextCursor && !loading && (
          <div className="mt-4">
            <button type="button" className="btn-secondary w-full" disabled={loadingMore} onClick={() => void load(kind, nextCursor)}>
              {loadingMore ? 'Caricamento…' : 'Carica altri'}
            </button>
          </div>
        )}
      </div>
    </Shell>
  )
}
