export type SearchScope = 'video' | 'comments' | 'proposals'

export type SearchScopeInfo = {
  id: SearchScope
  /** Etichetta nel selettore di ambito. */
  label: string
  /** Pagina che accetta `?q=` per questo ambito. */
  path: string
  placeholder: string
  /** Complemento usato nel nome accessibile del bottone. */
  target: string
}

/**
 * Ambiti della ricerca globale della topbar. Video resta il primo e il
 * predefinito: è il comportamento storico della barra.
 */
export const SEARCH_SCOPES: SearchScopeInfo[] = [
  { id: 'video', label: 'Video', path: '/videos', placeholder: 'Cerca nei video…', target: 'nei video' },
  { id: 'comments', label: 'Commenti', path: '/comments', placeholder: 'Cerca nei commenti…', target: 'nei commenti' },
  { id: 'proposals', label: 'Proposte', path: '/proposals', placeholder: 'Cerca nelle proposte…', target: 'nelle proposte' },
]

export function searchScope(scope: SearchScope): SearchScopeInfo {
  return SEARCH_SCOPES.find((entry) => entry.id === scope) ?? SEARCH_SCOPES[0]
}

/** Link della ricerca globale: `/videos?q=…`, `/comments?q=…`, `/proposals?q=…`. */
export function buildSearchHref(scope: SearchScope, rawQuery: string): string {
  const entry = searchScope(scope)
  const query = rawQuery.trim()
  return query ? `${entry.path}?q=${encodeURIComponent(query)}` : entry.path
}

/** Legge `q` dalla query string di una pagina (es. `window.location.search`). */
export function readSearchQuery(search: string): string {
  return (new URLSearchParams(search).get('q') || '').trim()
}
