'use client'
import Link from 'next/link'
import { usePathname } from 'next/navigation'

const items = [
  ['Panoramica', '/dashboard', '▦'],
  ['Musica', '/music', '♪'],
  ['Release', '/releases', '↑'],
  ['Social', '/social', '◎'],
] as const

export function MobileNav({ onMore }: { onMore: () => void }) {
  const path = usePathname()
  return (
    <nav aria-label="Navigazione rapida" className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-5 border-t border-slate-800 bg-slate-950 pb-[env(safe-area-inset-bottom)] md:hidden">
      {items.map(([label, href, icon]) => {
        const active = path === href
        return (
          <Link
            key={href}
            href={href}
            aria-current={active ? 'page' : undefined}
            className={`relative flex min-h-[56px] flex-col items-center justify-center gap-0.5 text-xs ${active ? 'font-semibold text-sky-400' : 'text-slate-400'}`}
          >
            {active && <span aria-hidden="true" className="absolute inset-x-4 top-0 h-0.5 rounded-full bg-sky-400" />}
            <span aria-hidden="true" className="text-base">{icon}</span>
            {label}
          </Link>
        )
      })}
      <button type="button" onClick={onMore} className="flex min-h-[56px] flex-col items-center justify-center gap-0.5 text-xs text-slate-400">
        <span aria-hidden="true" className="text-base">⋯</span>
        Altro
      </button>
    </nav>
  )
}
