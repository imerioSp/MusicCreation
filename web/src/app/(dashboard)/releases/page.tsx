'use client'
import { useEffect, useState } from 'react'
import { Shell } from '@/components/Shell'
import { SafeAction, type SafeActionResult } from '@/components/SafeAction'
import { StatusBadge } from '@/components/StatusBadge'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'

function ReleasePreview({ item }: { item: any }) {
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2"><span className="font-medium text-slate-200">{item.title || item.id}</span><StatusBadge status={item.status} /></div>
      <div className="text-xs text-slate-400">Canale: {item.channel || 'non indicato'}</div>
      <div className="flex flex-wrap gap-3 text-xs">
        {item.spotify_url && <a href={item.spotify_url} target="_blank" rel="noreferrer">Spotify ↗</a>}
        {item.youtube_url && <a href={item.youtube_url} target="_blank" rel="noreferrer">YouTube ↗</a>}
      </div>
      <p className="rounded-lg border border-amber-800 bg-amber-950/30 p-2 text-xs text-amber-200">
        L’azione avvia il workflow di pubblicazione della release. Non si può annullare da qui: controlla brano, canale e stato prima di confermare.
      </p>
    </div>
  )
}

export default function ReleasesPage() {
  const [items, setItems] = useState<any[]>([])
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(true)
  const [toast, setToast] = useState('')

  async function load() {
    setLoading(true); setErr('')
    const j = await fetch('/api/gui/releases').then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) setItems(j.data?.items || [])
    else setErr(j.error || 'Errore')
    setLoading(false)
  }
  useEffect(() => { load() }, [])
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(''), 4000); return () => clearTimeout(t) }, [toast])

  async function launch(id: string): Promise<SafeActionResult> {
    const j = await fetch(`/api/gui/releases/${encodeURIComponent(id)}/launch`, { method: 'POST' }).then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) { setToast('Release avviata: controlla lo stato qui sotto.'); await load(); return { ok: true } }
    return { ok: false, error: j.error || 'Errore' }
  }

  return (
    <Shell title="Release (DistroBot)">
      <div aria-live="polite" className="sr-only">{toast}</div>
      {err && <ErrorBanner error={err} onRetry={load} />}
      {loading && <SkeletonList />}
      {!loading && !err && items.length === 0 && <EmptyState>Nessuna release trovata.</EmptyState>}
      <div className="space-y-3">
        {items.map((it: any) => (
          <article key={it.id || it.title} className="card flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="truncate font-medium">{it.title || it.id}</h2>
                <StatusBadge status={it.status} />
              </div>
              <div className="mt-1 text-xs text-slate-400">{it.channel || 'Canale non indicato'}</div>
              <div className="mt-1 flex flex-wrap gap-3 text-xs">
                {it.spotify_url && <a href={it.spotify_url} target="_blank" rel="noreferrer">Spotify ↗</a>}
                {it.youtube_url && <a href={it.youtube_url} target="_blank" rel="noreferrer">YouTube ↗</a>}
              </div>
            </div>
            <SafeAction
              label="Lancia release"
              confirmTitle="Lancia release"
              confirmLabel="Lancia release"
              preview={<ReleasePreview item={it} />}
              onRun={() => launch(it.id)}
              onDone={(r) => { if (!r.ok) setErr(r.error || 'Errore') }}
            />
          </article>
        ))}
      </div>
    </Shell>
  )
}
