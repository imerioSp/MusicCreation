'use client'

import { useId } from 'react'
import { useRouter } from 'next/navigation'

/**
 * Ricerca globale: un vero `<input type="search">` dentro un form con ruolo search.
 * Finché le pagine Commenti/Proposte non esistono (PR 2) la query apre la lista Video,
 * l'unica con ricerca lato server già disponibile.
 */
export function SearchBox({ className = '' }: { className?: string }) {
  const router = useRouter()
  const inputId = useId()

  function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const value = String(new FormData(event.currentTarget).get('q') || '').trim()
    if (value) router.push(`/videos?q=${encodeURIComponent(value)}`)
  }

  return (
    <form role="search" onSubmit={onSubmit} className={`flex items-center gap-2 ${className}`}>
      <label htmlFor={inputId} className="sr-only">
        Cerca video, canali, stati
      </label>
      <input
        id={inputId}
        name="q"
        type="search"
        className="input min-w-0 flex-1"
        placeholder="Cerca nei video…"
        autoComplete="off"
      />
      <button type="submit" className="btn-secondary btn-icon" aria-label="Cerca">
        <span aria-hidden="true">⌕</span>
      </button>
    </form>
  )
}
