'use client'
import { useState } from 'react'
import { useRouter } from 'next/navigation'
export default function LoginPage() {
  const [password, setPassword] = useState(''); const [error, setError] = useState(''); const [loading, setLoading] = useState(false); const router = useRouter()
  async function submit(e: React.FormEvent) { e.preventDefault(); setLoading(true); setError(''); const r = await fetch('/api/gui/auth/login', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ password }) }); const j = await r.json().catch(()=>null); setLoading(false); if (!r.ok || !j?.ok) { setError(j?.error || 'Login fallito'); return } router.push('/dashboard'); router.refresh() }
  return <main className="min-h-screen flex items-center justify-center p-6"><form onSubmit={submit} className="card w-full max-w-sm space-y-4"><div><h1 className="text-xl font-semibold">MusicCreation GUI</h1><p className="text-sm text-slate-400">Accesso admin</p></div><div><label className="label" htmlFor="password">Password</label><input id="password" name="password" autoComplete="current-password" className="input" type="password" value={password} onChange={e=>setPassword(e.target.value)} /></div>{error && <div role="alert" className="text-sm text-rose-400">{error}</div>}<button className="btn w-full" disabled={loading} type="submit">{loading ? 'Accesso...' : 'Entra'}</button></form></main>
}
