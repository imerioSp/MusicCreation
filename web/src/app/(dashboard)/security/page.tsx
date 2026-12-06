'use client'
import { useEffect, useState } from 'react'
import { Shell } from '@/components/Shell'
export default function SecurityPage() {
  const [data,setData]=useState<any>(null); const [err,setErr]=useState('')
  useEffect(()=>{ fetch('/api/gui/security/webhook').then(r=>r.json()).then(j=>{ if(j.ok) setData(j.data); else setErr(j.error||'Errore') }).catch(e=>setErr(String(e))) }, [])
  const rows = [['Telegram webhook secret', data?.telegramWebhookSecretConfigured], ['ALLOWED_USER_ID configurato', data?.allowedUserConfigured], ['YT_OAUTH_STATE_SECRET configurato', data?.ytOauthStateSecretConfigured], ['INTERNAL_API_SECRET configurato', data?.internalApiSecretConfigured]]
  return <Shell title="Sicurezza / Webhook">{err && <div className="text-rose-400 mb-3">{err}</div>}<div className="card space-y-2">{rows.map(([k,v])=> (<div key={String(k)} className="flex justify-between border-b border-slate-800 py-2 text-sm"><span>{k as any}</span><span className={v ? 'text-emerald-400' : 'text-rose-400'}>{v ? 'OK' : 'MANCANTE'}</span></div>))}<p className="text-xs text-slate-400 pt-2">I valori dei secret non vengono mai esposti. Webhook Telegram fail-closed (secret + allowlist).</p></div></Shell>
}
