'use client'

import { useId, useState } from 'react'
import { usePathname, useRouter } from 'next/navigation'
import { SEARCH_SCOPES, buildSearchHref, searchScope, type SearchScope } from '@/lib/global-search'

/**
 * Ricerca globale (l'ambito iniziale segue la pagina): un vero `<input type="search">` dentro un form con ruolo search.
 * Il selettore di ambito decide dove aprire la query: Video (predefinito, come
 * prima), Commenti o Proposte, che leggono `q` lato server.
 */
export function SearchBox({ className = '' }: { className?: string }) {
  const router = useRouter()
  const inputId = useId()
  const scopeId = useId()
  const pathname = usePathname() || ''
  const pageScope: SearchScope = pathname.startsWith('/comments') ? 'comments' : pathname.startsWith('/proposals') ? 'proposals' : 'video'
  const [scope, setScope] = useState<SearchScope>(pageScope)
  const current = searchScope(scope)

  function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const value = String(new FormData(event.currentTarget).get('q') || '').trim()
    // Anche la query vuota naviga: così la ricerca già applicata viene pulita.
    router.push(buildSearchHref(scope, value))
  }

  return (
    <form role="search" onSubmit={onSubmit} className={`flex items-center gap-2 ${className}`}>
      <label htmlFor={inputId} className="sr-only">
        Cerca commenti, proposte, video, brani
      </label>
      <input
        id={inputId}
        name="q"
        type="search"
        className="input min-w-0 flex-1"
        placeholder={current.placeholder}
        autoComplete="off"
      />
      <label htmlFor={scopeId} className="sr-only">
        Cerca in
      </label>
      <select
        id={scopeId}
        name="scope"
        className="input shrink-0"
        style={{ width: 'auto' }}
        value={scope}
        onChange={(event) => setScope(event.target.value as SearchScope)}
      >
        {SEARCH_SCOPES.map((entry) => (
          <option key={entry.id} value={entry.id}>
            {entry.label}
          </option>
        ))}
      </select>
      <button type="submit" className="btn-secondary btn-icon" aria-label={`Cerca ${current.target}`}>
        <span aria-hidden="true">⌕</span>
      </button>
    </form>
  )
}
