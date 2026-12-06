'use client'
import { useEffect, useState } from 'react'
import { Shell } from '@/components/Shell'

type CardKey = 'mails' | 'replies' | 'unsubs' | 'yt_audit' | 'yt_schedule' | 'yt_playlist' | 'social'

const CARDS: { key: CardKey; label: string; pendingKey: string }[] = [
  { key: 'mails', label: 'Mail pending', pendingKey: 'mails' },
  { key: 'replies', label: 'Reply pending', pendingKey: 'replies' },
  { key: 'unsubs', label: 'Unsub pending', pendingKey: 'unsubs' },
  { key: 'yt_audit', label: 'Proposte YT', pendingKey: 'yt_proposals' },
  { key: 'yt_schedule', label: 'Schedule YT', pendingKey: 'yt_schedule' },
  { key: 'yt_playlist', label: 'Playlist YT', pendingKey: 'yt_playlist' },
  { key: 'social', label: 'Proposte Social', pendingKey: 'social' },
]

async function jget(url: string) {
  const r = await fetch(url)
  return r.json().catch(() => ({ ok: false, error: 'invalid_json' }))
}
async function jpost(url: string) {
  const r = await fetch(url, { method: 'POST' })
  return r.json().catch(() => ({ ok: false, error: 'invalid_json' }))
}

export default function DashboardPage() {
  const [data, setData] = useState<any>(null)
  const [err, setErr] = useState('')
  const [selected, setSelected] = useState<CardKey | null>(null)
  const [items, setItems] = useState<any[]>([])
  const [loadingItems, setLoadingItems] = useState(false)
  const [actionMsg, setActionMsg] = useState('')

  async function loadDashboard() {
    const j = await jget('/api/gui/dashboard')
    if (j.ok) setData(j.data); else setErr(j.error || 'Errore')
  }
  useEffect(() => { loadDashboard() }, [])

  async function loadItems(key: CardKey) {
    setLoadingItems(true); setActionMsg(''); setErr('')
    let j: any
    if (key === 'mails' || key === 'replies' || key === 'unsubs') {
      j = await jget('/api/gui/mail/pending')
      if (j.ok) {
        const map: any = { mails: j.data?.mails || [], replies: j.data?.replies || [], unsubs: j.data?.unsubs || [] }
        setItems(map[key] || [])
      } else setErr(j.error || 'Errore')
    } else if (key === 'social') {
      j = await jget('/api/gui/social/proposals')
      if (j.ok) setItems(j.data?.items || []); else setErr(j.error || 'Errore')
    } else {
      const type = key === 'yt_audit' ? 'audit' : key === 'yt_schedule' ? 'schedule' : 'playlist'
      j = await jget('/api/gui/youtube/proposals?type=' + type)
      if (j.ok) setItems(j.data?.items || []); else setErr(j.error || 'Errore')
    }
    setLoadingItems(false)
  }

  function onSelect(key: CardKey) {
    if (selected === key) { setSelected(null); setItems([]); return }
    setSelected(key)
    loadItems(key)
  }

  async function act(item: any) {
    if (!selected) return
    setActionMsg(''); setErr('')
    let url = ''
    if (selected === 'mails') url = '/api/gui/mail/mail/' + encodeURIComponent(item.id) + '/' + item._action
    else if (selected === 'unsubs') url = '/api/gui/mail/unsub/' + encodeURIComponent(item.id) + '/' + item._action
    else if (selected === 'social') url = '/api/gui/social/proposals/' + encodeURIComponent(item.id) + '/' + item._action
    else {
      const type = selected === 'yt_audit' ? 'audit' : selected === 'yt_schedule' ? 'schedule' : 'playlist'
      url = '/api/gui/youtube/proposals/' + encodeURIComponent(item.id) + '/' + item._action + '?type=' + type
    }
    const j = await jpost(url)
    if (j.ok) { setActionMsg('Azione completata'); await loadItems(selected); await loadDashboard() }
    else setErr(j.error || 'Errore')
  }

  const p = data?.pending || {}
  const selectedCard = CARDS.find(c => c.key === selected)

  function renderItem(it: any) {
    const status = String(it.status || 'pending')
    const isPending = status === 'pending'
    const title = it.subject || it.title || it.service || it.name || it.id || '(senza titolo)'
    const sub = it.from || it.account || it.channel || it.artist || it.note || ''
    return (
      <div key={String(it.id || title)} className="flex items-center justify-between gap-3 border-b border-slate-800 pb-2 text-sm">
        <div className="min-w-0">
          <div className="font-medium truncate">{String(title)}</div>
          <div className="text-xs text-slate-400 truncate">{sub ? String(sub) + ' · ' : ''}stato: {status}</div>
        </div>
        <div className="flex gap-2 shrink-0">
          {selected === 'replies' ? (
            <span className="text-xs text-slate-400">solo lettura</span>
          ) : isPending ? (
            <>
              <button className="btn" onClick={() => act({ ...it, _action: (selected === 'mails' || selected === 'unsubs') ? 'approve' : 'apply' })}>Approva</button>
              <button className="btn-secondary" onClick={() => act({ ...it, _action: (selected === 'mails' || selected === 'unsubs') ? 'discard' : 'ignore' })}>Rifiuta</button>
            </>
          ) : (
            <span className="text-xs text-slate-500">già gestito</span>
          )}
        </div>
      </div>
    )
  }

  return <Shell title="Dashboard">
    {err && <div className="text-rose-400 mb-4">{err}</div>}
    {actionMsg && <div className="text-emerald-400 mb-4">{actionMsg}</div>}
    <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-6">
      {CARDS.map((c) => (
        <button key={c.key} onClick={() => onSelect(c.key)} className={"card text-left transition " + (selected === c.key ? 'ring-2 ring-sky-500' : 'hover:border-slate-600')}>
          <div className="text-xs text-slate-400">{c.label}</div>
          <div className="text-2xl font-semibold">{(p as any)[c.pendingKey] ?? '—'}</div>
          <div className="text-[11px] text-slate-500 mt-1">{selected === c.key ? 'Chiudi elenco' : 'Apri elenco'}</div>
        </button>
      ))}
    </div>

    {selected && selectedCard && (
      <div className="card mb-6">
        <div className="flex items-center justify-between mb-3">
          <h2 className="font-medium">{selectedCard.label} — elenco</h2>
          <button className="btn-secondary" onClick={() => loadItems(selected)}>Aggiorna</button>
        </div>
        {loadingItems && <div className="text-slate-400 text-sm">Caricamento...</div>}
        {!loadingItems && items.length === 0 && <div className="text-slate-400 text-sm">Nessun elemento.</div>}
        {!loadingItems && items.length > 0 && <div className="space-y-2">{items.map(renderItem)}</div>}
      </div>
    )}

    <div className="grid md:grid-cols-2 gap-4">
      <div className="card"><h2 className="font-medium mb-3">Ultimi lavori</h2><div className="space-y-2 text-sm">{(data?.runs||[]).map((r:any)=>(<div key={r.id} className="flex justify-between gap-2 border-b border-slate-800 pb-2"><span>{r.name}</span><span className="text-slate-400">{r.conclusion || r.status}</span></div>))}{!data && <div className="text-slate-400">Caricamento...</div>}</div></div>
      <div className="card"><h2 className="font-medium mb-3">Ultime idee/brani</h2><div className="space-y-2 text-sm">{(data?.recent||[]).map((r:any)=>(<div key={r.id || r.title} className="flex justify-between gap-2 border-b border-slate-800 pb-2"><span className="truncate">{r.title || r.id}</span><span className="text-slate-400">{r.status}</span></div>))}{!data && <div className="text-slate-400">Caricamento...</div>}</div></div>
    </div>
  </Shell>
}
