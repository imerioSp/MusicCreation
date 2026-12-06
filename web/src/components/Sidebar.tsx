'use client'
import Link from 'next/link'
import { usePathname, useRouter } from 'next/navigation'
const items = [['Dashboard','/dashboard'],['Lavori','/jobs'],['Musica','/music'],['Release','/releases'],['Social','/social'],['YouTube','/youtube'],['Token/Costi','/tokens'],['Mail','/mail'],['Sicurezza','/security']]
export function Sidebar() {
  const path = usePathname(); const router = useRouter()
  async function logout() { await fetch('/api/gui/auth/logout', { method: 'POST' }); router.push('/login'); router.refresh() }
  return <aside className="w-56 shrink-0 border-r border-slate-800 bg-slate-950 p-4 min-h-screen">
    <div className="mb-6"><div className="text-lg font-semibold">MusicCreation</div><div className="text-xs text-slate-400">GUI admin</div></div>
    <nav className="space-y-1">{items.map(([label, href]) => <Link key={href} href={href} className={`block rounded-lg px-3 py-2 text-sm ${path===href ? 'bg-slate-800 text-white' : 'text-slate-300 hover:bg-slate-900'}`}>{label}</Link>)}</nav>
    <button onClick={logout} className="mt-8 text-sm text-slate-400 hover:text-white">Logout</button>
  </aside>
}
