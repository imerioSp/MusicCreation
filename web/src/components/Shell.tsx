'use client'

import { useState } from 'react'
import { MobileNav } from './MobileNav'
import { SearchBox } from './SearchBox'
import { Sidebar } from './Sidebar'

export function Shell({ title, children }: { title: string; children: React.ReactNode }) {
  const [menuOpen, setMenuOpen] = useState(false)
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
              aria-expanded={menuOpen}
              aria-controls="app-sidebar"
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
          {children}
        </main>
      </div>
      <MobileNav onMore={() => setMenuOpen(true)} />
    </div>
  )
}
