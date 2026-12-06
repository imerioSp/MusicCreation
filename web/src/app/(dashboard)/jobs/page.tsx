'use client'
import { useEffect, useState } from 'react'
import { Shell } from '@/components/Shell'
export default function JobsPage() {
  const [items, setItems] = useState<any[]>([]); const [err, setErr] = useState('')
  useEffect(()=>{ fetch('/api/gui/jobs').then(r=>r.json()).then(j=>{ if(j.ok) setItems(j.data?.items||[]); else setErr(j.error||'Errore') }).catch(e=>setErr(String(e))) }, [])
  return <Shell title="Lavori / Actions">{err && <div className="text-rose-400 mb-4">{err}</div>}<div className="card"><div className="space-y-2">{items.map((r:any)=>(<div key={r.id} className="flex items-center justify-between gap-3 border-b border-slate-800 pb-2 text-sm"><div><div className="font-medium">{r.name}</div><div className="text-slate-400">{r.event} · {r.created_at}</div></div><div className="flex items-center gap-3"><span className="text-slate-300">{r.conclusion || r.status}</span>{r.html_url && <a href={r.html_url} target="_blank">Apri</a>}</div></div>))}{items.length===0 && !err && <div className="text-slate-400">Nessun job trovato.</div>}</div></div></Shell>
}
