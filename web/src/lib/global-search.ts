export type SearchScope =
  | 'video'
  | 'comments'
  | 'proposals'
  | 'music'
  | 'releases'
  | 'social'
  | 'youtube'
  | 'mail'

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
 * predefinito: è il comportamento storico della barra. Ogni pagina elencata
 * legge `q` dall'URL e filtra la propria coda.
 */
export const SEARCH_SCOPES: SearchScopeInfo[] = [
  { id: 'video', label: 'Video', path: '/videos', placeholder: 'Cerca nei video…', target: 'nei video' },
  { id: 'comments', label: 'Commenti', path: '/comments', placeholder: 'Cerca nei commenti…', target: 'nei commenti' },
  { id: 'proposals', label: 'Proposte', path: '/proposals', placeholder: 'Cerca nelle proposte…', target: 'nelle proposte' },
  { id: 'music', label: 'Musica', path: '/music', placeholder: 'Cerca nei brani…', target: 'nei brani' },
  { id: 'releases', label: 'Release', path: '/releases', placeholder: 'Cerca nelle release…', target: 'nelle release' },
  { id: 'social', label: 'Social', path: '/social', placeholder: 'Cerca nelle proposte social…', target: 'nelle proposte social' },
  { id: 'youtube', label: 'YouTube', path: '/youtube', placeholder: 'Cerca nelle proposte YouTube…', target: 'nelle proposte YouTube' },
  { id: 'mail', label: 'Mail', path: '/mail', placeholder: 'Cerca nella posta…', target: 'nella posta' },
]

export function searchScope(scope: SearchScope): SearchScopeInfo {
  return SEARCH_SCOPES.find((entry) => entry.id === scope) ?? SEARCH_SCOPES[0]
}

/** Link della ricerca globale: `/videos?q=…`, `/comments?q=…`, `/proposals?q=…` e così via. */
export function buildSearchHref(scope: SearchScope, rawQuery: string): string {
  const entry = searchScope(scope)
  const query = rawQuery.trim()
  return query ? `${entry.path}?q=${encodeURIComponent(query)}` : entry.path
}

/** Legge `q` dalla query string di una pagina (es. `window.location.search`). */
export function readSearchQuery(search: string): string {
  return (new URLSearchParams(search).get('q') || '').trim()
}

/**
 * Link della stessa pagina con `q` aggiornata (o rimossa se vuota), mantenendo
 * gli altri parametri: serve a tenere l'URL allineato ai filtri di ricerca.
 */
export function withSearchQuery(scope: SearchScope, search: string, rawQuery: string): string {
  const params = new URLSearchParams(search)
  const query = rawQuery.trim()
  if (query) params.set('q', query)
  else params.delete('q')
  const qs = params.toString()
  return qs ? `${searchScope(scope).path}?${qs}` : searchScope(scope).path
}
