'use client'
import { useEffect, useRef, useState } from 'react'
import { Shell } from '@/components/Shell'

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

async function jget(url: string) { const r = await fetch(url); return r.json().catch(() => ({ ok: false, error: 'invalid_json' })) }
async function jpost(url: string) { const r = await fetch(url, { method: 'POST' }); return r.json().catch(() => ({ ok: false, error: 'invalid_json' })) }

function actionLabel(card: CardDef, action: 'approve' | 'reject') {
  if (card.kind === 'mail') return action === 'approve' ? 'Approva e invia' : 'Rifiuta'
  if (card.kind === 'unsub') return action === 'approve' ? 'Approva' : 'Rifiuta'
  if (card.kind === 'yt' || card.kind === 'social') return action === 'approve' ? 'Apply' : 'Ignora'
  return action === 'approve' ? 'Approva' : 'Rifiuta'
}

export default function DashboardPage() {
  const [data, setData] = useState<any>(null)
  const [err, setErr] = useState('')
  const [selected, setSelected] = useState<CardKey | null>(null)
  const [items, setItems] = useState<any[]>([])
  const [loadingItems, setLoadingItems] = useState(false)
  const [listErr, setListErr] = useState('')
  const [toast, setToast] = useState('')
  const [confirmAction, setConfirmAction] = useState<{ item: any; action: 'approve' | 'reject' } | null>(null)
  const drawerRef = useRef<HTMLDivElement | null>(null)
  const closeBtnRef = useRef<HTMLButtonElement | null>(null)
  const lastFocusRef = useRef<HTMLElement | null>(null)

  async function loadDashboard() {
    const j = await jget('/api/gui/dashboard')
    if (j.ok) setData(j.data); else setErr(j.error || 'Errore')
  }
  useEffect(() => { loadDashboard() }, [])
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(''), 3500); return () => clearTimeout(t) }, [toast])

  const selectedCard = CARDS.find(c => c.key === selected) || null

  async function loadItems(key: CardKey) {
    const card = CARDS.find(c => c.key === key); if (!card) return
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
    setConfirmAction(null)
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
      if (e.key === 'Escape') { e.preventDefault(); if (confirmAction) { setConfirmAction(null); return } closeDrawer(); return }
      if (e.key === 'Tab') {
        const root = drawerRef.current; if (!root) return
        const focusables = Array.from(root.querySelectorAll<HTMLElement>('button:not([disabled]), [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')).filter(el => !el.hasAttribute('disabled'))
        if (focusables.length === 0) return
        const first = focusables[0]; const last = focusables[focusables.length - 1]
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus() }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus() }
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [selected, confirmAction])

  async function runAction(item: any, action: 'approve' | 'reject') {
    if (!selectedCard) return
    setErr(''); setListErr('')
    let url = ''
    if (selectedCard.kind === 'mail') url = '/api/gui/mail/mail/' + encodeURIComponent(item.id) + '/' + (action === 'approve' ? 'approve' : 'discard')
    else if (selectedCard.kind === 'unsub') url = '/api/gui/mail/unsub/' + encodeURIComponent(item.id) + '/' + (action === 'approve' ? 'approve' : 'discard')
    else if (selectedCard.kind === 'social') url = '/api/gui/social/proposals/' + encodeURIComponent(item.id) + '/' + (action === 'approve' ? 'apply' : 'ignore')
    else if (selectedCard.kind === 'yt') url = '/api/gui/youtube/proposals/' + encodeURIComponent(item.id) + '/' + (action === 'approve' ? 'apply' : 'ignore') + '?type=' + (selectedCard.ytType || 'audit')
    else return
    const j = await jpost(url)
    if (j.ok) {
      setToast(action === 'approve' ? 'Azione completata.' : 'Elemento rifiutato/ignorato.')
      setConfirmAction(null)
      await loadItems(selectedCard.key)
      await loadDashboard()
    } else {
      setListErr(j.error || 'Azione non riuscita')
      setConfirmAction(null)
    }
  }

  function requestAction(item: any, action: 'approve' | 'reject') {
    setConfirmAction({ item, action })
  }

  const p = data?.pending || {}

  function renderItem(it: any) {
    if (!selectedCard) return null
    const status = String(it.status || 'pending')
    const isPending = status === 'pending'
    const terminal = !isPending
    const title = it.subject || it.title || it.service || it.name || it.id || '(senza titolo)'
    const source = it.from || it.account || it.channel || it.artist || it.source || ''
    const when = it.date || it.created_at || it.updated_at || it.detected_at || ''
    return (
      <div key={String(it.id || title)} className="border-b border-slate-800 py-3">
        <div className="min-w-0">
          <div className="font-medium text-sm break-words">{String(title)}</div>
          <div className="text-xs text-slate-400 mt-1 break-words">
            {it.id ? <span>ID: {String(it.id)}</span> : null}
            {source ? <span>{it.id ? ' · ' : ''}Fonte: {String(source)}</span> : null}
            <span>{(it.id || source) ? ' · ' : ''}Stato: {status}</span>
            {when ? <span> · {String(when)}</span> : null}
          </div>
        </div>
        <div className="mt-2 flex flex-wrap gap-2">
          {selectedCard.kind === 'reply' ? (
            <span className="text-xs text-slate-400 py-2">Solo lettura (nessuna azione disponibile).</span>
          ) : (
            <>
              <button className="btn min-h-[44px]" disabled={terminal} onClick={() => requestAction(it, 'approve')}>{actionLabel(selectedCard, 'approve')}</button>
              <button className="btn-secondary min-h-[44px]" disabled={terminal} onClick={() => requestAction(it, 'reject')}>{actionLabel(selectedCard, 'reject')}</button>
              {terminal && <span className="text-xs text-slate-500 self-center">Elemento già gestito.</span>}
            </>
          )}
        </div>
      </div>
    )
  }

  const confirmTitle = confirmAction && selectedCard ? (confirmAction.action === 'approve' ? actionLabel(selectedCard, 'approve') : actionLabel(selectedCard, 'reject')) : ''
  const confirmBody = (() => {
    if (!confirmAction || !selectedCard) return ''
    const it = confirmAction.item
    const name = it.subject || it.title || it.service || it.name || it.id || 'elemento'
    if (confirmAction.action === 'reject') return `Confermi di rifiutare/ignorare "${name}"? Lo stato verrà aggiornato.`
    if (selectedCard.kind === 'mail') return `Confermi "Approva e invia" per "${name}"? L'azione può inviare/dispatchare l'elemento.`
    if (selectedCard.kind === 'unsub') return `Confermi l'approvazione unsubscribe per "${name}"?`
    return `Confermi "Apply" per "${name}"? Verrà eseguito il dispatch/applicazione della proposta.`
  })()

  return <Shell title="Dashboard">
    <div className="sr-only" aria-live="polite">{toast}</div>
    {err && <div className="text-rose-400 mb-4">{err}</div>}
    {toast && <div className="mb-4 rounded-lg border border-emerald-700 bg-emerald-950/40 px-3 py-2 text-sm text-emerald-300">{toast}</div>}

    <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-6">
      {CARDS.map((c) => {
        const count = (p as any)[c.pendingKey]
        return (
          <button
            key={c.key}
            onClick={(e) => openDrawer(c.key, e.currentTarget)}
            className={"card text-left transition min-h-[88px] " + (selected === c.key ? 'ring-2 ring-sky-500' : 'hover:border-slate-600')}
            aria-label={`${c.label}: ${count ?? 'non disponibile'}. Apri elenco`}
            aria-haspopup="dialog"
            aria-expanded={selected === c.key}
          >
            <div className="text-xs text-slate-400">{c.label}</div>
            <div className="text-2xl font-semibold">{count ?? '—'}</div>
            <div className="text-[11px] text-slate-500 mt-1">Apri elenco</div>
          </button>
        )
      })}
    </div>

    <div className="grid md:grid-cols-2 gap-4">
      <div className="card"><h2 className="font-medium mb-3">Ultimi lavori</h2><div className="space-y-2 text-sm">{(data?.runs||[]).map((r:any)=>(<div key={r.id} className="flex justify-between gap-2 border-b border-slate-800 pb-2"><span>{r.name}</span><span className="text-slate-400">{r.conclusion || r.status}</span></div>))}{!data && <div className="text-slate-400">Caricamento...</div>}</div></div>
      <div className="card"><h2 className="font-medium mb-3">Ultime idee/brani</h2><div className="space-y-2 text-sm">{(data?.recent||[]).map((r:any)=>(<div key={r.id || r.title} className="flex justify-between gap-2 border-b border-slate-800 pb-2"><span className="truncate">{r.title || r.id}</span><span className="text-slate-400">{r.status}</span></div>))}{!data && <div className="text-slate-400">Caricamento...</div>}</div></div>
    </div>

    {selected && selectedCard && (
      <div className="fixed inset-0 z-50">
        <div className="absolute inset-0 bg-black/40" onClick={closeDrawer} aria-hidden="true"></div>
        <div ref={drawerRef} role="dialog" aria-modal="true" aria-label={`Coda — ${selectedCard.label}`} className="absolute right-0 top-0 h-full w-full max-w-xl bg-slate-950 border-l border-slate-800 shadow-2xl flex flex-col">
          <div className="p-4 border-b border-slate-800 flex items-start justify-between gap-3">
            <div>
              <h2 className="text-lg font-semibold">Coda — {selectedCard.label}</h2>
              <div className="mt-1 text-xs text-slate-400">Elementi pending: <span className="inline-flex items-center rounded-full bg-slate-800 px-2 py-0.5 text-slate-200">{(p as any)[selectedCard.pendingKey] ?? '—'}</span></div>
            </div>
            <div className="flex gap-2">
              <button className="btn-secondary min-h-[44px]" onClick={() => loadItems(selectedCard.key)}>Aggiorna</button>
              <button ref={closeBtnRef} className="btn-secondary min-h-[44px]" onClick={closeDrawer} aria-label="Chiudi coda">Chiudi</button>
            </div>
          </div>
          <div className="p-4 overflow-y-auto flex-1">
            {listErr && <div className="mb-3 rounded-lg border border-rose-800 bg-rose-950/30 p-3 text-sm text-rose-300">
              <div>Non ho potuto caricare la coda. Riprova.</div>
              <div className="text-xs text-rose-400 mt-1">{listErr}</div>
              <button className="btn-secondary mt-2 min-h-[44px]" onClick={() => loadItems(selectedCard.key)}>Riprova</button>
            </div>}
            {loadingItems && <div className="space-y-3" aria-label="Caricamento">
              {[1,2,3].map(i => <div key={i} className="animate-pulse border-b border-slate-800 pb-3"><div className="h-4 bg-slate-800 rounded w-3/4 mb-2"></div><div className="h-3 bg-slate-900 rounded w-1/2"></div></div>)}
            </div>}
            {!loadingItems && !listErr && items.length === 0 && <div className="text-sm text-slate-400">Nessun elemento in coda.</div>}
            {!loadingItems && !listErr && items.length > 0 && <div>{items.map(renderItem)}</div>}
          </div>
        </div>
      </div>
    )}

    {confirmAction && selectedCard && (
      <div className="fixed inset-0 z-[60] flex items-center justify-center p-4">
        <div className="absolute inset-0 bg-black/50" onClick={() => setConfirmAction(null)} aria-hidden="true"></div>
        <div role="dialog" aria-modal="true" aria-label="Conferma azione" className="relative w-full max-w-md rounded-xl border border-slate-700 bg-slate-950 p-4 shadow-2xl">
          <h3 className="text-base font-semibold mb-2">{confirmTitle}</h3>
          <p className="text-sm text-slate-300 mb-4">{confirmBody}</p>
          <div className="flex justify-end gap-2">
            <button className="btn-secondary min-h-[44px]" onClick={() => setConfirmAction(null)}>Annulla</button>
            <button className="btn min-h-[44px]" onClick={() => runAction(confirmAction.item, confirmAction.action)}>Conferma</button>
          </div>
        </div>
      </div>
    )}
  </Shell>
}
