'use client'
import { useState } from 'react'
import { MobileNav } from './MobileNav'
import { Sidebar } from './Sidebar'

export function Shell({ title, children }: { title: string; children: React.ReactNode }) {
  const [menuOpen, setMenuOpen] = useState(false)
  return (
    <div className="min-h-screen md:flex">
      <a href="#main-content" className="skip-link">Vai al contenuto</a>
      <Sidebar open={menuOpen} onClose={() => setMenuOpen(false)} />
      <div className="min-w-0 flex-1 pb-20 md:pb-0">
        <header className="sticky top-0 z-30 flex items-center gap-3 border-b border-slate-800 bg-slate-950/90 px-4 py-3 backdrop-blur md:px-6">
          <button
            type="button"
            className="btn-secondary md:hidden"
            aria-label="Apri menu"
            aria-expanded={menuOpen}
            aria-controls="app-sidebar"
            onClick={() => setMenuOpen(true)}
          >
            <span aria-hidden="true">☰</span>
          </button>
          <h1 className="text-xl font-semibold md:text-2xl">{title}</h1>
        </header>
        <main id="main-content" tabIndex={-1} className="p-4 md:p-6">{children}</main>
      </div>
      <MobileNav onMore={() => setMenuOpen(true)} />
    </div>
  )
}
