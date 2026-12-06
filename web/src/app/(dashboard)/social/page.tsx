'use client'
import { useEffect, useState } from 'react'
import { Shell } from '@/components/Shell'
export default function SocialPage() {
  const [items,setItems]=useState<any[]>([]); const [err,setErr]=useState('')
  async function load(){ const j=await fetch('/api/gui/social/proposals').then(r=>r.json()).catch(e=>({ok:false,error:String(e)})); if(j.ok) setItems(j.data?.items||[]); else setErr(j.error||'Errore') }
  useEffect(()=>{ load() }, [])
  async function act(id:string, action:string){ const j=await fetch(`/api/gui/social/proposals/${encodeURIComponent(id)}/${action}`,{method:'POST'}).then(r=>r.json()); if(j.ok) load(); else setErr(j.error||'Errore') }
  return <Shell title="Social (SocialBot)">{err && <div className="text-rose-400 mb-3">{err}</div>}<div className="card space-y-3">{items.map((it:any)=>(<div key={it.id} className="border-b border-slate-800 pb-3 flex items-center justify-between gap-3"><div><div className="font-medium">{it.title || it.id}</div><div className="text-xs text-slate-400">stato: {it.status || 'pending'}</div></div><div className="flex gap-2"><button className="btn" onClick={()=>act(it.id,'apply')}>Applica</button><button className="btn-secondary" onClick={()=>act(it.id,'ignore')}>Ignora</button></div></div>))}{items.length===0 && <div className="text-slate-400">Nessuna proposta social.</div>}</div></Shell>
}
