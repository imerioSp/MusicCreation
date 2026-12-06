'use client'
import { useEffect, useState } from 'react'
import { Shell } from '@/components/Shell'
const kinds = [['audit','Audit'],['schedule','Schedule'],['playlist','Playlist']] as const
export default function YouTubePage() {
  const [kind,setKind]=useState<'audit'|'schedule'|'playlist'>('audit'); const [items,setItems]=useState<any[]>([]); const [err,setErr]=useState(''); const [msg,setMsg]=useState('')
  async function load(k=kind){ const j=await fetch(`/api/gui/youtube/proposals?type=${k}`).then(r=>r.json()).catch(e=>({ok:false,error:String(e)})); if(j.ok) setItems(j.data?.items||[]); else setErr(j.error||'Errore') }
  useEffect(()=>{ load(kind) }, [kind])
  async function act(id:string, action:string){ const j=await fetch(`/api/gui/youtube/proposals/${encodeURIComponent(id)}/${action}?type=${kind}`,{method:'POST'}).then(r=>r.json()); if(j.ok) load(); else setErr(j.error||'Errore') }
  async function runAudit(){ setMsg(''); const j=await fetch('/api/gui/youtube/audit/run',{method:'POST'}).then(r=>r.json()); if(j.ok) setMsg('Audit avviato'); else setErr(j.error||'Errore') }
  return <Shell title="YouTube (audit/schedule/playlist)">{err && <div className="text-rose-400 mb-3">{err}</div>}{msg && <div className="text-emerald-400 mb-3">{msg}</div>}
    <div className="flex gap-2 mb-4">{kinds.map(([k,label])=> <button key={k} className={kind===k?'btn':'btn-secondary'} onClick={()=>setKind(k as any)}>{label}</button>)}<button className="btn-secondary ml-auto" onClick={runAudit}>Esegui audit</button></div>
    <div className="card space-y-3">{items.map((it:any)=>(<div key={it.id} className="border-b border-slate-800 pb-3 flex items-center justify-between gap-3"><div><div className="font-medium">{it.title || it.id}</div><div className="text-xs text-slate-400">stato: {it.status || 'pending'}</div></div><div className="flex gap-2"><button className="btn" onClick={()=>act(it.id,'apply')}>Applica</button><button className="btn-secondary" onClick={()=>act(it.id,'ignore')}>Ignora</button></div></div>))}{items.length===0 && <div className="text-slate-400">Nessuna proposta.</div>}</div></Shell>
}
