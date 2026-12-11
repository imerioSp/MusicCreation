'use client'
import { useEffect, useState } from 'react'
import { Shell } from '@/components/Shell'
import { StatusBadge } from '@/components/StatusBadge'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'

async function post(url: string, body?: any) { const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) }); return r.json() }

function RatingControl({ id, onRate }: { id: string; onRate: (rating: number) => void }) {
  const [value, setValue] = useState('')
  const selectId = `rating-${id}`
  return (
    <div className="flex items-center gap-2">
      <label className="text-xs text-slate-400" htmlFor={selectId}>Voto</label>
      <select id={selectId} className="input w-auto" value={value} onChange={(e) => setValue(e.target.value)}>
        <option value="">—</option>
        {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n} {n === 1 ? 'stella' : 'stelle'}</option>)}
      </select>
      <button type="button" className="btn-secondary" disabled={!value} onClick={() => { onRate(Number(value)); setValue('') }}>Salva voto</button>
    </div>
  )
}

export default function MusicPage() {
  const [items, setItems] = useState<any[]>([]); const [err, setErr] = useState(''); const [msg, setMsg] = useState(''); const [loading, setLoading] = useState(true)
  const [prompt, setPrompt] = useState(''); const [genre, setGenre] = useState('Pop / Dance'); const [market, setMarket] = useState('Italian'); const [busy, setBusy] = useState('')

  async function load() {
    setLoading(true); setErr('')
    const j = await fetch('/api/gui/music/ideas?limit=100').then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) setItems(j.data?.items || []); else setErr(j.error || 'Errore')
    setLoading(false)
  }
  useEffect(() => { load() }, [])

  async function act(id: string, action: string, body?: any) {
    setMsg(''); setBusy(id + ':' + action)
    const j = await post(`/api/gui/music/ideas/${encodeURIComponent(id)}/${action}`, body)
    setBusy('')
    if (j.ok) { setMsg(`Fatto: ${action === 'rate' ? 'voto salvato' : action === 'approve' ? 'brano approvato' : 'brano rifiutato'}.`); load() } else setErr(j.error || 'Errore')
  }
  async function generate() {
    setMsg(''); setBusy('generate')
    const j = await post('/api/gui/music/generate', { prompt, genre, market })
    setBusy('')
    if (j.ok) { setMsg('Generazione avviata.'); setPrompt('') } else setErr(j.error || 'Errore')
  }

  return (
    <Shell title="Musica (MusicBot)">
      <div aria-live="polite" className="sr-only">{msg}</div>
      {err && <ErrorBanner error={err} onRetry={load} />}
      {msg && <div className="mb-3 rounded-lg border border-emerald-800 bg-emerald-950/40 px-3 py-2 text-sm text-emerald-300">{msg}</div>}
      <section className="card mb-4 space-y-3">
        <h2 className="font-medium">Genera nuova idea/brano</h2>
        <div>
          <label className="label" htmlFor="music-prompt">Prompt</label>
          <textarea id="music-prompt" className="input" value={prompt} onChange={(e) => setPrompt(e.target.value)} />
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div><label className="label" htmlFor="music-genre">Genere</label><input id="music-genre" className="input" value={genre} onChange={(e) => setGenre(e.target.value)} /></div>
          <div><label className="label" htmlFor="music-market">Mercato</label><input id="music-market" className="input" value={market} onChange={(e) => setMarket(e.target.value)} /></div>
        </div>
        <button type="button" className="btn" onClick={generate} disabled={!prompt.trim() || busy === 'generate'} aria-busy={busy === 'generate'}>
          {busy === 'generate' ? 'Generazione…' : 'Genera brano'}
        </button>
      </section>
      <section className="card">
        <h2 className="mb-3 font-medium">Idee / History</h2>
        {loading && <SkeletonList />}
        {!loading && items.length === 0 && <EmptyState>Nessuna idea.</EmptyState>}
        <div className="space-y-3">
          {items.map((it: any) => (
            <div key={it.id || it.title} className="border-b border-slate-800 pb-3 last:border-0 last:pb-0">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="break-words font-medium">{it.title || '(senza titolo)'}</div>
                  <div className="text-xs text-slate-400">{it.genre || ''} {it.channel ? '· ' + it.channel : ''}</div>
                </div>
                <StatusBadge status={it.status} />
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <button type="button" className="btn" disabled={busy === it.id + ':approve'} onClick={() => act(it.id, 'approve')}>Approva e genera</button>
                <button type="button" className="btn-secondary" disabled={busy === it.id + ':reject'} onClick={() => act(it.id, 'reject')}>Rifiuta</button>
                <RatingControl id={String(it.id)} onRate={(rating) => act(it.id, 'rate', { rating })} />
              </div>
            </div>
          ))}
        </div>
      </section>
    </Shell>
  )
}
