'use client'
import { useEffect, useState } from 'react'
import { Shell } from '@/components/Shell'
export default function ReleasesPage() {
  const [items,setItems]=useState<any[]>([]); const [msg,setMsg]=useState(''); const [err,setErr]=useState('')
  async function load(){ const j=await fetch('/api/gui/releases').then(r=>r.json()).catch(e=>({ok:false,error:String(e)})); if(j.ok) setItems(j.data?.items||[]); else setErr(j.error||'Errore') }
  useEffect(()=>{ load() }, [])
  async function launch(id:string){ setMsg(''); const j=await fetch(`/api/gui/releases/${encodeURIComponent(id)}/launch`,{method:'POST'}).then(r=>r.json()); if(j.ok) setMsg(`Release lanciata: ${id}`); else setErr(j.error||'Errore') }
  return <Shell title="Release (DistroBot)">{err && <div className="text-rose-400 mb-3">{err}</div>}{msg && <div className="text-emerald-400 mb-3">{msg}</div>}<div className="card space-y-3">{items.map((it:any)=>(<div key={it.id || it.title} className="border-b border-slate-800 pb-3 flex items-center justify-between gap-3"><div><div className="font-medium">{it.title || it.id}</div><div className="text-xs text-slate-400">{it.status} · {it.channel||''}</div></div><button className="btn" onClick={()=>launch(it.id)}>Lancia release</button></div>))}{items.length===0 && <div className="text-slate-400">Nessuna release trovata.</div>}</div></Shell>
}
