'use client'
import { useEffect, useRef } from 'react'
import Link from 'next/link'
import { usePathname, useRouter } from 'next/navigation'

const items = [
  ['Dashboard', '/dashboard'],
  ['Lavori', '/jobs'],
  ['Musica', '/music'],
  ['Release', '/releases'],
  ['Social', '/social'],
  ['Video', '/videos'],
  ['YouTube', '/youtube'],
  ['Token/Costi', '/tokens'],
  ['Mail', '/mail'],
  ['Sicurezza', '/security'],
] as const

export function Sidebar({ open, onClose }: { open: boolean; onClose: () => void }) {
  const path = usePathname()
  const router = useRouter()
  const panelRef = useRef<HTMLDivElement | null>(null)
  const closeRef = useRef<HTMLButtonElement | null>(null)
  const triggerRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    if (!open) return
    triggerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    closeRef.current?.focus()
    return () => {
      const el = triggerRef.current
      triggerRef.current = null
      if (el) setTimeout(() => el.focus(), 0)
    }
  }, [open])

  useEffect(() => {
    if (!open) return
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') { e.preventDefault(); onClose(); return }
      if (e.key !== 'Tab') return
      const root = panelRef.current
      if (!root) return
      const focusables = Array.from(root.querySelectorAll<HTMLElement>('button:not([disabled]), [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')).filter((el) => !el.hasAttribute('disabled'))
      if (focusables.length === 0) return
      const first = focusables[0]
      const last = focusables[focusables.length - 1]
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus() }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus() }
      else if (!root.contains(document.activeElement)) { e.preventDefault(); first.focus() }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onClose])

  async function logout() {
    await fetch('/api/gui/auth/logout', { method: 'POST' })
    router.push('/login')
    router.refresh()
  }

  const nav = (
    <nav className="space-y-1" aria-label="Sezioni principali">
      {items.map(([label, href]) => {
        const active = path === href
        return (
          <Link
            key={href}
            href={href}
            onClick={onClose}
            aria-current={active ? 'page' : undefined}
            className={`flex min-h-[44px] items-center rounded-lg border-l-2 px-3 text-sm ${active ? 'border-sky-400 bg-slate-800 text-white' : 'border-transparent text-slate-300 hover:bg-slate-900'}`}
          >
            {label}
          </Link>
        )
      })}
    </nav>
  )

  return (
    <>
      <aside className="hidden w-64 shrink-0 flex-col border-r border-slate-800 bg-slate-950 p-4 md:flex">
        <div className="mb-6">
          <div className="text-lg font-semibold">MusicCreation</div>
          <div className="text-xs text-slate-400">GUI admin</div>
        </div>
        {nav}
        <button onClick={logout} className="mt-auto min-h-[44px] text-left text-sm text-slate-400 hover:text-white">Logout</button>
      </aside>

      {open && (
        <div ref={panelRef} className="fixed inset-0 z-50 md:hidden" role="dialog" aria-modal="true" aria-label="Menu di navigazione">
          <div className="absolute inset-0 bg-black/60" onClick={onClose} aria-hidden="true"></div>
          <aside id="app-sidebar" className="absolute left-0 top-0 flex h-full w-72 flex-col overflow-y-auto border-r border-slate-800 bg-slate-950 p-4">
            <div className="mb-6 flex items-start justify-between gap-3">
              <div>
                <div className="text-lg font-semibold">MusicCreation</div>
                <div className="text-xs text-slate-400">GUI admin</div>
              </div>
              <button ref={closeRef} className="btn-secondary" onClick={onClose} aria-label="Chiudi menu">Chiudi</button>
            </div>
            {nav}
            <button onClick={logout} className="mt-8 min-h-[44px] text-left text-sm text-slate-400">Logout</button>
          </aside>
        </div>
      )}
    </>
  )
}
