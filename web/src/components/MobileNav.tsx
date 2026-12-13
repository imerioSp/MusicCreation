'use client'

import Link from 'next/link'
import { usePathname } from 'next/navigation'

const items = [
  ['Panoramica', '/dashboard', '▦'],
  ['Commenti', '/comments', '◍'],
  ['Proposte', '/proposals', '≡'],
  ['Video', '/videos', '▶'],
] as const

export function MobileNav({ onMore }: { onMore: () => void }) {
  const path = usePathname()
  return (
    <nav
      aria-label="Navigazione rapida"
      className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-5 border-t border-mc-border bg-mc-bg pb-[env(safe-area-inset-bottom)] md:hidden"
    >
      {items.map(([label, href, icon]) => {
        const active = path === href || (href !== '/dashboard' && path.startsWith(href + '/'))
        return (
          <Link
            key={href}
            href={href}
            aria-current={active ? 'page' : undefined}
            className={`relative flex min-h-[56px] flex-col items-center justify-center gap-0.5 text-xs ${
              active ? 'font-semibold text-mc-brand' : 'text-mc-text-2'
            }`}
          >
            {active && <span aria-hidden="true" className="absolute inset-x-4 top-0 h-0.5 rounded-full bg-mc-brand" />}
            <span aria-hidden="true" className="text-base">
              {icon}
            </span>
            {label}
          </Link>
        )
      })}
      <button
        type="button"
        onClick={onMore}
        aria-controls="app-sidebar"
        className="flex min-h-[56px] flex-col items-center justify-center gap-0.5 text-xs text-mc-text-2"
      >
        <span aria-hidden="true" className="text-base">
          ⋯
        </span>
        Altro
      </button>
    </nav>
  )
}
