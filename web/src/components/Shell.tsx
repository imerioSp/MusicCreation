'use client'

import { useEffect, useState } from 'react'
import { SESSION_EXPIRED_EVENT } from '@/lib/session-expiry'
import { MobileNav } from './MobileNav'
import { SearchBox } from './SearchBox'
import { SessionExpiredDialog } from './SessionExpiredDialog'
import { Sidebar } from './Sidebar'

export function Shell({ title, children }: { title: string; children: React.ReactNode }) {
  const [menuOpen, setMenuOpen] = useState(false)
  const [sessionExpired, setSessionExpired] = useState(false)
  const [sessionRenewed, setSessionRenewed] = useState(false)

  // Un 401 da qualsiasi azione apre il dialogo qui: la pagina sotto non viene smontata.
  useEffect(() => {
    const open = () => setSessionExpired(true)
    window.addEventListener(SESSION_EXPIRED_EVENT, open)
    return () => window.removeEventListener(SESSION_EXPIRED_EVENT, open)
  }, [])

  return (
    <div className="min-h-screen lg:flex">
      <a href="#main-content" className="skip-link">
        Vai al contenuto
      </a>
      <Sidebar open={menuOpen} onClose={() => setMenuOpen(false)} />
      <div className="min-w-0 flex-1 pb-20 md:pb-0">
        <header className="sticky top-0 z-30 border-b border-mc-border bg-mc-bg/95 backdrop-blur">
          <div className="flex items-center gap-3 px-4 py-2 md:px-6">
            <button
              type="button"
              className="btn-secondary btn-icon lg:hidden"
              aria-label="Apri menu"
              aria-haspopup="dialog"
              aria-expanded={menuOpen}
              aria-controls={menuOpen ? 'app-sidebar' : undefined}
              onClick={() => setMenuOpen(true)}
            >
              <span aria-hidden="true">☰</span>
            </button>
            <h1 className="min-w-0 truncate text-lg font-semibold md:text-2xl">{title}</h1>
            <div className="ml-auto hidden w-full max-w-sm md:block">
              <SearchBox />
            </div>
          </div>
          <div className="px-4 pb-2 md:hidden">
            <SearchBox />
          </div>
        </header>
        <main id="main-content" tabIndex={-1} className="mx-auto w-full max-w-content p-4 md:p-6">
          {sessionRenewed && (
            <div role="status" className="mb-4 flex flex-wrap items-center gap-2 rounded-lg border border-mc-border-strong bg-mc-surface-2 p-3 text-sm">
              <span>Sessione rinnovata. Puoi riprovare l’azione: i dati inseriti sono ancora qui.</span>
              <button type="button" className="btn-ghost ml-auto" onClick={() => setSessionRenewed(false)}>
                Chiudi
              </button>
            </div>
          )}
          {children}
        </main>
      </div>
      <MobileNav onMore={() => setMenuOpen(true)} menuOpen={menuOpen} />
      <SessionExpiredDialog
        open={sessionExpired}
        onClose={() => setSessionExpired(false)}
        onLoggedIn={() => {
          setSessionExpired(false)
          setSessionRenewed(true)
        }}
      />
    </div>
  )
}
