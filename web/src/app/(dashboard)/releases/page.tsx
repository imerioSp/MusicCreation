'use client'
import { channelLabel } from '@/lib/channels'
import { useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { useSearchParams } from 'next/navigation'
import { Shell } from '@/components/Shell'
import { SafeAction, type SafeActionResult } from '@/components/SafeAction'
import { StatusBadge } from '@/components/StatusBadge'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'
import { ToastRegion, type ToastItem } from '@/components/ui/Toast'
import { flowLink, type FlowLink } from '@/lib/flow'
import { readSearchQuery } from '@/lib/global-search'
import { humanError } from '@/lib/errors'

function ReleasePreview({ item }: { item: any }) {
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2"><span className="font-medium text-mc-text">{item.title || item.id}</span><StatusBadge status={item.status} /></div>
      <div className="text-xs text-mc-text-3">Canale: {channelLabel(item.channel) || 'non indicato'}</div>
      <div className="flex flex-wrap gap-3 text-xs">
        {item.spotify_url && <a href={item.spotify_url} target="_blank" rel="noreferrer" className="link-touch">Spotify ↗</a>}
        {item.youtube_url && <a href={item.youtube_url} target="_blank" rel="noreferrer" className="link-touch">YouTube ↗</a>}
      </div>
      <p className="rounded-lg border border-mc-warn bg-[var(--mc-warn-bg)] p-2 text-xs text-mc-warn">
        L’azione avvia il workflow di pubblicazione della release. Non si può annullare da qui: controlla brano, canale e stato prima di confermare.
      </p>
    </div>
  )
}

export default function ReleasesPage() {
  const searchParams = useSearchParams()
  const urlQuery = readSearchQuery(searchParams.toString())
  const [items, setItems] = useState<any[]>([])
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [toast, setToast] = useState<Omit<ToastItem, 'id'> | null>(null)
  const [nextStep, setNextStep] = useState<FlowLink | null>(null)
  /** Stato del lancio per riga: il toast da solo sparisce e non dice quale release. */
  const [launching, setLaunching] = useState<Record<string, 'running' | 'done' | 'error'>>({})

  const load = useCallback(async (cursor?: string) => {
    if (cursor) setLoadingMore(true)
    else setLoading(true)
    setErr('')
    const params = new URLSearchParams({ limit: '200' })
    if (urlQuery) params.set('q', urlQuery)
    if (cursor) params.set('cursor', cursor)
    const j = await fetch(`/api/gui/releases?${params.toString()}`)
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

  async function launch(id: string): Promise<SafeActionResult> {
    setLaunching((previous) => ({ ...previous, [id]: 'running' }))
    const j = await fetch(`/api/gui/releases/${encodeURIComponent(id)}/launch`, { method: 'POST' }).then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) {
      setLaunching((previous) => ({ ...previous, [id]: 'done' }))
      setToast({ tone: 'success', message: 'Release avviata: controlla lo stato qui sotto.' })
      await load()
      return { ok: true }
    }
    setLaunching((previous) => ({ ...previous, [id]: 'error' }))
    setToast({ tone: 'error', message: humanError(j.error).message })
    return { ok: false, error: j.error || 'Errore' }
  }

  const publicationStep = flowLink('publication')

  return (
    <Shell title="Release (DistroBot)">
      <ToastRegion toasts={toast ? [{ id: 'releases', ...toast }] : []} onDismiss={() => setToast(null)} />
      {err && <ErrorBanner error={err} onRetry={() => load()} />}
      {nextStep && (
        <div role="status" className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-mc-border-strong bg-mc-surface-2 px-3 py-2 text-sm">
          <span>Release avviata. Fase successiva:</span>
          <Link href={nextStep.href} className="link-touch font-medium">{nextStep.label} →</Link>
          <span className="text-xs text-mc-text-3">{nextStep.hint}</span>
          <button type="button" className="btn-ghost ml-auto" onClick={() => setNextStep(null)}>Chiudi</button>
        </div>
      )}
      {loading && <SkeletonList />}
      {!loading && !err && items.length === 0 && <EmptyState>{urlQuery ? 'Nessuna release corrisponde alla ricerca.' : 'Nessuna release trovata.'}</EmptyState>}
      <div className="space-y-3">
        {items.map((it: any) => (
          <article key={it.id || it.title} className="card flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="truncate font-medium">{it.title || it.id}</h2>
                <StatusBadge status={it.status} />
              </div>
              <div className="mt-1 text-xs text-mc-text-3">{channelLabel(it.channel) || 'Canale non indicato'}</div>
              <div className="mt-1 flex flex-wrap gap-3 text-xs">
                {it.spotify_url && <a href={it.spotify_url} target="_blank" rel="noreferrer" className="link-touch">Spotify ↗</a>}
                {it.youtube_url && <a href={it.youtube_url} target="_blank" rel="noreferrer" className="link-touch">YouTube ↗</a>}
              </div>
            </div>
            <div className="flex flex-col items-start gap-1 sm:items-end">
              <SafeAction
                label="Lancia release"
                confirmTitle="Lancia release"
                confirmLabel="Lancia release"
                preview={<ReleasePreview item={it} />}
                disabled={launching[it.id] === 'running'}
                onRun={() => launch(it.id)}
                onDone={(r) => { if (r.ok) setNextStep(publicationStep) }}
              />
              {launching[it.id] === 'running' && <span role="status" className="text-xs text-mc-text-3">Lancio in corso…</span>}
              {launching[it.id] === 'done' && <span role="status" className="text-xs text-mc-ok">Release avviata.</span>}
              {launching[it.id] === 'error' && <span role="status" className="text-xs text-mc-bad">Lancio non riuscito: riprova dal pulsante.</span>}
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
