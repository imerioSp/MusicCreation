'use client'
import { channelLabel } from '@/lib/channels'
import { useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { useSearchParams } from 'next/navigation'
import { Shell } from '@/components/Shell'
import { SafeAction, type SafeActionResult } from '@/components/SafeAction'
import { StatusBadge } from '@/components/StatusBadge'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'
import { flowLink, type FlowLink } from '@/lib/flow'
import { readSearchQuery } from '@/lib/global-search'

async function post(url: string, body?: any) { const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) }); return r.json() }

function RatingControl({ id, onRate }: { id: string; onRate: (rating: number) => void }) {
  const [value, setValue] = useState('')
  const selectId = `rating-${id}`
  return (
    <div className="flex items-center gap-2">
      <label className="text-xs text-mc-text-3" htmlFor={selectId}>Voto</label>
      <select id={selectId} className="input w-auto" value={value} onChange={(e) => setValue(e.target.value)}>
        <option value="">—</option>
        {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n} {n === 1 ? 'stella' : 'stelle'}</option>)}
      </select>
      <button type="button" className="btn-secondary" disabled={!value} onClick={() => { onRate(Number(value)); setValue('') }}>Salva voto</button>
    </div>
  )
}

function NextStepBanner({ step, onClose }: { step: FlowLink; onClose: () => void }) {
  return (
    <div role="status" className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-mc-border-strong bg-mc-surface-2 px-3 py-2 text-sm">
      <span>Fatto. Fase successiva:</span>
      <Link href={step.href} className="link-touch font-medium">{step.label} →</Link>
      <span className="text-xs text-mc-text-3">{step.hint}</span>
      <button type="button" className="btn-ghost ml-auto" onClick={onClose}>Chiudi</button>
    </div>
  )
}

export default function MusicPage() {
  const searchParams = useSearchParams()
  const urlQuery = readSearchQuery(searchParams.toString())
  const [items, setItems] = useState<any[]>([])
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [generating, setGenerating] = useState(false)
  const [nextStep, setNextStep] = useState<FlowLink | null>(null)
  const [prompt, setPrompt] = useState('')
  const [genre, setGenre] = useState(process.env.NEXT_PUBLIC_DEFAULT_GENRE || '')
  const [market, setMarket] = useState(process.env.NEXT_PUBLIC_DEFAULT_MARKET || '')

  const load = useCallback(async (cursor?: string) => {
    if (cursor) setLoadingMore(true)
    else setLoading(true)
    setErr('')
    const params = new URLSearchParams({ limit: '100' })
    if (urlQuery) params.set('q', urlQuery)
    if (cursor) params.set('cursor', cursor)
    const j = await fetch(`/api/gui/music/ideas?${params.toString()}`)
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

  async function act(id: string, action: string, body?: any): Promise<SafeActionResult> {
    setMsg('')
    const j = await post(`/api/gui/music/ideas/${encodeURIComponent(id)}/${action}`, body)
    if (j.ok) {
      setMsg(`Fatto: ${action === 'rate' ? 'voto salvato' : action === 'approve' ? 'brano approvato' : 'brano ignorato'}.`)
      await load()
      return { ok: true }
    }
    return { ok: false, error: j.error || 'Errore' }
  }

  async function generate() {
    setMsg('')
    setGenerating(true)
    const j = await post('/api/gui/music/generate', { prompt, genre: genre.trim() || undefined, market: market.trim() || undefined })
    setGenerating(false)
    if (j.ok) {
      setMsg('Generazione avviata.')
      setPrompt('')
      await load()
    } else setErr(j.error || 'Errore')
  }

  const proposalStep = flowLink('proposal')

  return (
    <Shell title="Musica">
      <div aria-live="polite" className="sr-only">{msg}</div>
      {err && <ErrorBanner error={err} onRetry={() => load()} />}
      {nextStep && <NextStepBanner step={nextStep} onClose={() => setNextStep(null)} />}
      {msg && <div className="mb-3 rounded-lg border border-mc-ok bg-[var(--mc-ok-bg)] px-3 py-2 text-sm text-mc-ok">{msg}</div>}
      <section className="card mb-4 space-y-3">
        <h2 className="font-medium">Genera nuova idea/brano</h2>
        <div>
          <label className="label" htmlFor="music-prompt">Prompt</label>
          <textarea id="music-prompt" className="input" value={prompt} onChange={(e) => setPrompt(e.target.value)} />
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div><label className="label" htmlFor="music-genre">Genere</label><input id="music-genre" className="input" value={genre} placeholder="es. Pop" onChange={(e) => setGenre(e.target.value)} /></div>
          <div><label className="label" htmlFor="music-market">Mercato</label><input id="music-market" className="input" value={market} placeholder="es. Italiano" onChange={(e) => setMarket(e.target.value)} /></div>
        </div>
        <button type="button" className="btn" onClick={generate} disabled={!prompt.trim() || generating} aria-busy={generating}>
          {generating ? 'Generazione…' : 'Genera brano'}
        </button>
      </section>
      <section className="card">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-medium">Idee / Storico</h2>
          <Link href={proposalStep.href} className="link-touch text-sm">{proposalStep.label} →</Link>
        </div>
        {loading && <SkeletonList />}
        {!loading && items.length === 0 && <EmptyState>{urlQuery ? 'Nessun brano corrisponde alla ricerca.' : 'Nessuna idea.'}</EmptyState>}
        <div className="space-y-3">
          {items.map((it: any) => (
            <div key={it.id || it.title} className="border-b border-mc-border pb-3 last:border-0 last:pb-0">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="break-words font-medium">{it.title || '(senza titolo)'}</div>
                  <div className="text-xs text-mc-text-3">{it.genre || ''} {it.channel ? '· ' + channelLabel(it.channel) : ''}</div>
                </div>
                <StatusBadge status={it.status} />
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <SafeAction
                  label="Approva e genera"
                  confirmTitle="Approvare e generare il brano?"
                  confirmLabel="Approva e genera"
                  preview={
                    <div className="space-y-2">
                      <div className="flex flex-wrap items-center gap-2"><span className="font-medium text-mc-text">{it.title || '(senza titolo)'}</span><StatusBadge status={it.status} /></div>
                      <p>Avvia la generazione del brano e lo fa avanzare nel ciclo proposta → release → pubblicazione. Non pubblica nulla su YouTube o social.</p>
                    </div>
                  }
                  onRun={() => act(it.id, 'approve')}
                  onDone={(result) => { if (result.ok) setNextStep(proposalStep) }}
                />
                <SafeAction
                  label="Ignora"
                  confirmTitle="Ignorare questa idea?"
                  confirmLabel="Ignora"
                  variant="secondary"
                  preview={
                    <div className="space-y-2">
                      <div className="flex flex-wrap items-center gap-2"><span className="font-medium text-mc-text">{it.title || '(senza titolo)'}</span><StatusBadge status={it.status} /></div>
                      <p>L’idea esce dalla coda e non verrà generata. Resta nello storico.</p>
                    </div>
                  }
                  onRun={() => act(it.id, 'reject')}
                />
                <RatingControl id={String(it.id)} onRate={(rating) => void act(it.id, 'rate', { rating })} />
              </div>
              {String(it.status).toLowerCase().startsWith('approved') && (
                <p className="mt-2 text-xs text-mc-text-3">
                  Approvata: <Link href={proposalStep.href} className="link-touch">{proposalStep.label} →</Link>
                </p>
              )}
            </div>
          ))}
        </div>
        {nextCursor && !loading && (
          <div className="mt-4">
            <button type="button" className="btn-secondary w-full" disabled={loadingMore} onClick={() => void load(nextCursor)}>
              {loadingMore ? 'Caricamento…' : 'Carica altri'}
            </button>
          </div>
        )}
      </section>
    </Shell>
  )
}
