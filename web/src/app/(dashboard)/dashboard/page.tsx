'use client'
import { useEffect, useState } from 'react'
import { Shell } from '@/components/Shell'
export default function DashboardPage() {
  const [data, setData] = useState<any>(null); const [err, setErr] = useState('')
  useEffect(() => { fetch('/api/gui/dashboard').then(r=>r.json()).then(j=>{ if(j.ok) setData(j.data); else setErr(j.error||'Errore') }).catch(e=>setErr(String(e))) }, [])
  const p = data?.pending || {}
  const cards = [['Mail pending', p.mails], ['Reply pending', p.replies], ['Unsub pending', p.unsubs], ['Proposte YT', p.yt_proposals], ['Schedule YT', p.yt_schedule], ['Playlist YT', p.yt_playlist], ['Proposte Social', p.social]]
  return <Shell title="Dashboard">{err && <div className="text-rose-400 mb-4">{err}</div>}
    <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-6">{cards.map(([label,val]) => <div key={String(label)} className="card"><div className="text-xs text-slate-400">{label}</div><div className="text-2xl font-semibold">{val ?? '—'}</div></div>)}</div>
    <div className="grid md:grid-cols-2 gap-4">
      <div className="card"><h2 className="font-medium mb-3">Ultimi lavori</h2><div className="space-y-2 text-sm">{(data?.runs||[]).map((r:any)=>(<div key={r.id} className="flex justify-between gap-2 border-b border-slate-800 pb-2"><span>{r.name}</span><span className="text-slate-400">{r.conclusion || r.status}</span></div>))}{!data && <div className="text-slate-400">Caricamento...</div>}</div></div>
      <div className="card"><h2 className="font-medium mb-3">Ultime idee/brani</h2><div className="space-y-2 text-sm">{(data?.recent||[]).map((r:any)=>(<div key={r.id || r.title} className="flex justify-between gap-2 border-b border-slate-800 pb-2"><span className="truncate">{r.title || r.id}</span><span className="text-slate-400">{r.status}</span></div>))}{!data && <div className="text-slate-400">Caricamento...</div>}</div></div>
    </div></Shell>
}
