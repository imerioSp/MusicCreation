'use client'
import { useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { ActionBar, type ProposalAction } from '@/components/ActionBar'
import { PlatformStatusList } from '@/components/PlatformStatusList'
import { Shell } from '@/components/Shell'
import { ErrorBanner, SkeletonList } from '@/components/States'
import { StatusBadge } from '@/components/StatusBadge'
import type { SafeActionResult } from '@/components/SafeAction'
import type { ProposalKind } from '@/lib/actions'
import { itemPreview, itemSource, itemTitle, itemWhen } from '@/lib/preview'
import { CHANNELS, type VideoStats } from '@/lib/video-model'

type CardKey = 'mails' | 'replies' | 'unsubs' | 'yt_audit' | 'yt_schedule' | 'yt_playlist' | 'social'
type CardDef = { key: CardKey; label: string; pendingKey: string; kind: 'mail' | 'unsub' | 'reply' | 'yt' | 'social'; ytType?: 'audit' | 'schedule' | 'playlist' }

const CARDS: CardDef[] = [
  { key: 'mails', label: 'Mail pending', pendingKey: 'mails', kind: 'mail' },
  { key: 'replies', label: 'Reply pending', pendingKey: 'replies', kind: 'reply' },
  { key: 'unsubs', label: 'Unsub pending', pendingKey: 'unsubs', kind: 'unsub' },
  { key: 'yt_audit', label: 'Proposte YT', pendingKey: 'yt_proposals', kind: 'yt', ytType: 'audit' },
  { key: 'yt_schedule', label: 'Schedule YT', pendingKey: 'yt_schedule', kind: 'yt', ytType: 'schedule' },
  { key: 'yt_playlist', label: 'Playlist YT', pendingKey: 'yt_playlist', kind: 'yt', ytType: 'playlist' },
  { key: 'social', label: 'Proposte Social', pendingKey: 'social', kind: 'social' },
]

function proposalKind(card: CardDef): ProposalKind {
  return card.kind === 'yt' ? 'youtube' : card.kind
}

async function jget(url: string) { const r = await fetch(url); return r.json().catch(() => ({ ok: false, error: 'invalid_json' })) }
async function jpost(url: string, body?: unknown) {
  const init: RequestInit = { method: 'POST' }
  if (body !== undefined) { init.headers = { 'Content-Type': 'application/json' }; init.body = JSON.stringify(body) }
  const r = await fetch(url, init)
  return r.json().catch(() => ({ ok: false, error: 'invalid_json' }))
}

export default function DashboardPage() {
  const [data, setData] = useState<any>(null)
  const [err, setErr] = useState('')
  const [selected, setSelected] = useState<CardKey | null>(null)
  const [items, setItems] = useState<any[]>([])
  const [loadingItems, setLoadingItems] = useState(false)
  const [listErr, setListErr] = useState('')
  const [toast, setToast] = useState('')
  const [videoStats, setVideoStats] = useState<VideoStats | null>(null)
  const [videoErr, setVideoErr] = useState('')
  const drawerRef = useRef<HTMLDivElement | null>(null)
  const closeBtnRef = useRef<HTMLButtonElement | null>(null)
  const lastFocusRef = useRef<HTMLElement | null>(null)

  async function loadDashboard() {
    const j = await jget('/api/gui/dashboard')
    if (j.ok) setData(j.data); else setErr(j.error || 'Errore')
  }
  async function loadVideoStats() {
    const j = await jget('/api/gui/videos/stats')
    if (j.ok) { setVideoStats(j.data); setVideoErr('') }
    else { setVideoStats(null); setVideoErr(j.error || 'Errore') }
  }
  useEffect(() => { loadDashboard(); loadVideoStats() }, [])
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(''), 4000); return () => clearTimeout(t) }, [toast])

  const selectedCard = CARDS.find((c) => c.key === selected) || null

  async function loadItems(key: CardKey) {
    const card = CARDS.find((c) => c.key === key); if (!card) return
    setLoadingItems(true); setListErr('')
    let j: any
    if (card.kind === 'mail' || card.kind === 'reply' || card.kind === 'unsub') {
      j = await jget('/api/gui/mail/pending')
      if (j.ok) {
        const map: any = { mails: j.data?.mails || [], replies: j.data?.replies || [], unsubs: j.data?.unsubs || [] }
        setItems(map[key] || [])
      } else { setListErr(j.error || 'Errore caricamento'); setItems([]) }
    } else if (card.kind === 'social') {
      j = await jget('/api/gui/social/proposals')
      if (j.ok) setItems(j.data?.items || []); else { setListErr(j.error || 'Errore caricamento'); setItems([]) }
    } else {
      j = await jget('/api/gui/youtube/proposals?type=' + (card.ytType || 'audit'))
      if (j.ok) setItems(j.data?.items || []); else { setListErr(j.error || 'Errore caricamento'); setItems([]) }
    }
    setLoadingItems(false)
  }

  function openDrawer(key: CardKey, trigger: HTMLElement) {
    lastFocusRef.current = trigger
    setSelected(key)
    setItems([])
    setListErr('')
    void loadItems(key)
  }
  function closeDrawer() {
    setSelected(null)
    setItems([])
    setListErr('')
    const el = lastFocusRef.current
    if (el) setTimeout(() => el.focus(), 0)
  }

  useEffect(() => {
    if (!selected) return
    closeBtnRef.current?.focus()
  }, [selected])

  useEffect(() => {
    if (!selected) return
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') { e.preventDefault(); closeDrawer(); return }
      if (e.key !== 'Tab') return
      const root = drawerRef.current; if (!root) return
      const focusables = Array.from(root.querySelectorAll<HTMLElement>('button:not([disabled]), [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')).filter((el) => !el.hasAttribute('disabled'))
      if (focusables.length === 0) return
      const first = focusables[0]; const last = focusables[focusables.length - 1]
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus() }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus() }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [selected])

  async function runAction(item: any, action: ProposalAction, platforms?: string[]): Promise<SafeActionResult> {
    if (!selectedCard) return { ok: false, error: 'no_card' }
    let base = ''
    if (selectedCard.kind === 'mail' || selectedCard.kind === 'unsub') {
      base = '/api/gui/mail/' + (selectedCard.kind === 'mail' ? 'mail' : 'unsub') + '/' + encodeURIComponent(item.id)
    } else if (selectedCard.kind === 'social') {
      base = '/api/gui/social/proposals/' + encodeURIComponent(item.id)
    } else if (selectedCard.kind === 'yt') {
      base = '/api/gui/youtube/proposals/' + encodeURIComponent(item.id) + '?type=' + (selectedCard.ytType || 'audit')
    } else {
      return { ok: false, error: 'unsupported' }
    }
    let actionPath: string = action
    if (action === 'approve') actionPath = selectedCard.kind === 'mail' || selectedCard.kind === 'unsub' ? 'approve' : 'apply'
    if (action === 'ignore') actionPath = selectedCard.kind === 'mail' || selectedCard.kind === 'unsub' ? 'discard' : 'ignore'
    if ((action === 'retry' || action === 'reapprove') && selectedCard.kind !== 'social' && selectedCard.kind !== 'yt') {
      return { ok: false, error: 'unsupported' }
    }
    const body = action === 'retry' ? { platforms: platforms || [] } : undefined
    const j = await jpost(base + '/' + actionPath, body)
    if (!j.ok) return { ok: false, error: j.error || 'Azione non riuscita' }
    await loadItems(selectedCard.key)
    await loadDashboard()
    return { ok: true }
  }

  const p = data?.pending || {}

  function renderItem(it: any) {
    if (!selectedCard) return null
    const title = itemTitle(it)
    const meta = [it.id ? String(it.id) : '', itemSource(it), itemWhen(it)].filter(Boolean).join(' · ')
    const text = itemPreview(it)
    return (
      <div key={String(it.id || title)} className="border-b border-slate-800 py-3 last:border-0">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="break-words text-sm font-medium">{title}</div>
            {meta && <div className="mt-1 break-words text-xs text-slate-400">{meta}</div>}
          </div>
          <StatusBadge status={it.status} />
        </div>
        {text && <p className="mt-1 line-clamp-2 whitespace-pre-wrap text-xs text-slate-400">{text}</p>}
        <PlatformStatusList item={it} />
        <div className="mt-2">
          <ActionBar
            item={it}
            kind={proposalKind(selectedCard)}
            onRun={(action) => runAction(it, action)}
            onDone={(r) => { if (r.ok) setToast('Azione completata.'); else setListErr(r.error || 'Azione non riuscita') }}
          />
        </div>
      </div>
    )
  }

  return (
    <Shell title="Dashboard">
      <div className="sr-only" aria-live="polite">{toast}</div>
      {err && <ErrorBanner error={err} onRetry={loadDashboard} />}
      {toast && <div className="mb-4 rounded-lg border border-emerald-700 bg-emerald-950/40 px-3 py-2 text-sm text-emerald-300">{toast}</div>}

      <div className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-4">
        {CARDS.map((c) => {
          const count = (p as any)[c.pendingKey]
          return (
            <button
              key={c.key}
              onClick={(e) => openDrawer(c.key, e.currentTarget)}
              className={'card min-h-[88px] text-left transition ' + (selected === c.key ? 'ring-2 ring-sky-500' : 'hover:border-slate-600')}
              aria-label={`${c.label}: ${count ?? 'non disponibile'}. Apri elenco`}
              aria-haspopup="dialog"
              aria-expanded={selected === c.key}
            >
              <div className="text-xs text-slate-400">{c.label}</div>
              <div className="text-2xl font-semibold">{count ?? '—'}</div>
              <div className="mt-1 text-xs text-slate-400">{count === undefined || count === null ? 'Non disponibile' : 'Apri elenco'}</div>
            </button>
          )
        })}
      </div>

      <div className="card mb-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-medium">Video (Notion)</h2>
          <Link href="/videos" className="text-sm">Apri elenco</Link>
        </div>
        {videoErr ? (
          <p className="mt-2 text-sm text-slate-400">
            {videoErr === 'notion_not_configured'
              ? 'Notion non è configurato: aggiungi NOTION_TOKEN e NOTION_DATABASE_ID su Vercel per vedere i contatori.'
              : 'Contatori video non disponibili in questo momento.'}
          </p>
        ) : !videoStats ? (
          <p className="mt-2 text-sm text-slate-400">Caricamento…</p>
        ) : (
          <>
            <div className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-4">
              <div><div className="text-xs text-slate-400">Totale video</div><div className="text-2xl font-semibold">{videoStats.total}</div></div>
              {CHANNELS.map((c) => (
                <div key={c.slug}><div className="text-xs text-slate-400">{c.label}</div><div className="text-2xl font-semibold">{videoStats.byChannel[c.slug] ?? 0}</div></div>
              ))}
              <div><div className="text-xs text-slate-400">Pubblicati</div><div className="text-2xl font-semibold">{videoStats.byPublicationStatus['Pubblicato'] ?? 0}</div></div>
            </div>
            {Object.keys(videoStats.byPublicationStatus).length > 0 && (
              <div className="mt-3 flex flex-wrap gap-2 text-xs">
                {Object.entries(videoStats.byPublicationStatus).map(([status, count]) => (
                  <span key={status} className="badge badge-neutral">{status}: {count}</span>
                ))}
              </div>
            )}
            {videoStats.truncated && <p className="mt-2 text-xs text-slate-400">Contatori calcolati sui video più recenti.</p>}
          </>
        )}
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <div className="card"><h2 className="mb-3 font-medium">Ultimi lavori</h2><div className="space-y-2 text-sm">{(data?.runs || []).map((r: any) => (<div key={r.id} className="flex justify-between gap-2 border-b border-slate-800 pb-2"><span>{r.name}</span><span className="text-slate-400">{r.conclusion || r.status}</span></div>))}{!data && <div className="text-slate-400">Caricamento…</div>}</div></div>
        <div className="card"><h2 className="mb-3 font-medium">Ultime idee/brani</h2><div className="space-y-2 text-sm">{(data?.recent || []).map((r: any) => (<div key={r.id || r.title} className="flex justify-between gap-2 border-b border-slate-800 pb-2"><span className="truncate">{r.title || r.id}</span><span className="text-slate-400">{r.status}</span></div>))}{!data && <div className="text-slate-400">Caricamento…</div>}</div></div>
      </div>

      {selected && selectedCard && (
        <div className="fixed inset-0 z-50">
          <div className="absolute inset-0 bg-black/40" onClick={closeDrawer} aria-hidden="true"></div>
          <div ref={drawerRef} role="dialog" aria-modal="true" aria-label={`Coda: ${selectedCard.label}`} className="absolute right-0 top-0 flex h-full w-full max-w-xl flex-col border-l border-slate-800 bg-slate-950 shadow-2xl">
            <div className="flex items-start justify-between gap-3 border-b border-slate-800 p-4">
              <div>
                <h2 className="text-lg font-semibold">Coda: {selectedCard.label}</h2>
                <div className="mt-1 text-xs text-slate-400">Elementi pending: <span className="inline-flex items-center rounded-full bg-slate-800 px-2 py-0.5 text-slate-200">{(p as any)[selectedCard.pendingKey] ?? '—'}</span></div>
              </div>
              <div className="flex gap-2">
                <button className="btn-secondary" onClick={() => loadItems(selectedCard.key)}>Aggiorna</button>
                <button ref={closeBtnRef} className="btn-secondary" onClick={closeDrawer} aria-label="Chiudi coda">Chiudi</button>
              </div>
            </div>
            <div className="flex-1 overflow-y-auto p-4">
              {listErr && <ErrorBanner error={listErr} onRetry={() => loadItems(selectedCard.key)} />}
              {loadingItems && <SkeletonList />}
              {!loadingItems && !listErr && items.length === 0 && <div className="text-sm text-slate-400">Nessun elemento in coda.</div>}
              {!loadingItems && !listErr && items.length > 0 && <div>{items.map(renderItem)}</div>}
            </div>
          </div>
        </div>
      )}
    </Shell>
  )
}
