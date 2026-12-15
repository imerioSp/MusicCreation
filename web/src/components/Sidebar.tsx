'use client'

import { useState } from 'react'
import Link from 'next/link'
import { usePathname, useRouter } from 'next/navigation'
import { Drawer } from './ui/Drawer'

/**
 * Voci comuni a sidebar desktop e menu mobile. Ogni pagina ha la sua voce:
 * Mail, Social e YouTube non sono più raggiungibili solo dalla dashboard.
 */
export const NAV_ITEMS = [
  ['Dashboard', '/dashboard', '▦'],
  ['Commenti', '/comments', '◍'],
  ['Proposte', '/proposals', '≡'],
  ['Musica', '/music', '♫'],
  ['Release', '/releases', '↑'],
  ['Video', '/videos', '▶'],
  ['Mail', '/mail', '✉'],
  ['Social', '/social', '⤴'],
  ['YouTube', '/youtube', '▷'],
  ['Token/Costi', '/tokens', '€'],
  ['Lavori', '/jobs', '⏱'],
  ['Sicurezza', '/security', '⛊'],
] as const

function NavLinks({ path, onNavigate, collapsed = false }: { path: string; onNavigate?: () => void; collapsed?: boolean }) {
  return (
    <nav aria-label="Sezioni principali" className="space-y-1">
      {NAV_ITEMS.map(([label, href, icon]) => {
        const active = path === href || (href !== '/dashboard' && path.startsWith(href + '/'))
        return (
          <Link
            key={href}
            href={href}
            onClick={onNavigate}
            aria-current={active ? 'page' : undefined}
            title={collapsed ? label : undefined}
            className={`flex min-h-[44px] items-center gap-3 rounded-lg border-l-2 text-sm ${
              active
                ? 'border-mc-brand bg-mc-surface-3 text-mc-text'
                : 'border-transparent text-mc-text-2 hover:bg-mc-surface-2 hover:text-mc-text'
            } ${collapsed ? 'justify-center px-0 xl:justify-start xl:px-3' : 'px-3'}`}
          >
            <span aria-hidden="true" className="text-base">
              {icon}
            </span>
            <span className={collapsed ? 'sr-only xl:not-sr-only' : ''}>{label}</span>
          </Link>
        )
      })}
    </nav>
  )
}

export function Sidebar({ open, onClose }: { open: boolean; onClose: () => void }) {
  const path = usePathname()
  const router = useRouter()
  const [loggingOut, setLoggingOut] = useState(false)

  async function logout() {
    setLoggingOut(true)
    await fetch('/api/gui/auth/logout', { method: 'POST' })
    router.push('/login')
    router.refresh()
  }

  return (
    <>
      {/* `sticky` + altezza schermo: la sidebar resta ferma mentre il contenuto scorre. */}
      <aside className="hidden shrink-0 flex-col border-r border-mc-border bg-mc-bg p-4 lg:sticky lg:top-0 lg:flex lg:h-screen lg:w-[72px] lg:overflow-y-auto xl:w-[248px]">
        <div className="mb-6 text-center xl:text-left">
          <div className="text-lg font-semibold">
            <span aria-hidden="true" className="xl:hidden">
              ♫
            </span>
            <span className="hidden xl:inline">MusicCreation</span>
            <span className="sr-only xl:hidden">MusicCreation</span>
          </div>
          <div className="hidden text-xs text-mc-text-3 xl:block">GUI admin</div>
        </div>
        <NavLinks path={path} collapsed />
        <button
          type="button"
          onClick={logout}
          disabled={loggingOut}
          className="mt-auto flex min-h-[44px] items-center gap-3 rounded-lg px-3 text-left text-sm text-mc-text-2 hover:bg-mc-surface-2 hover:text-mc-text disabled:text-mc-text-3"
        >
          <span aria-hidden="true">⏻</span>
          <span className="sr-only xl:not-sr-only">{loggingOut ? 'Uscita…' : 'Logout'}</span>
        </button>
      </aside>

      <Drawer open={open} onClose={onClose} title="Menu di navigazione" id="app-sidebar">
        <NavLinks path={path} onNavigate={onClose} />
        <button type="button" onClick={logout} disabled={loggingOut} className="mt-8 min-h-[44px] text-left text-sm text-mc-text-2">
          {loggingOut ? 'Uscita…' : 'Logout'}
        </button>
      </Drawer>
    </>
  )
}
