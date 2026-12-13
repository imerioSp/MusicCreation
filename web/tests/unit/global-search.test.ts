import { describe, expect, it } from 'vitest'
import { SEARCH_SCOPES, buildSearchHref, readSearchQuery, searchScope } from '@/lib/global-search'

describe('ricerca globale', () => {
  it('mantiene Video come primo ambito e comportamento storico', () => {
    expect(SEARCH_SCOPES[0].id).toBe('video')
    expect(buildSearchHref('video', 'spotify')).toBe('/videos?q=spotify')
  })

  it('apre Commenti e Proposte con il parametro q', () => {
    expect(buildSearchHref('comments', 'luca')).toBe('/comments?q=luca')
    expect(buildSearchHref('proposals', 'neon nights')).toBe('/proposals?q=neon%20nights')
  })

  it('taglia gli spazi e non aggiunge una q vuota', () => {
    expect(buildSearchHref('comments', '  honey  ')).toBe('/comments?q=honey')
    expect(buildSearchHref('proposals', '   ')).toBe('/proposals')
  })

  it('legge q dalla query string della pagina', () => {
    expect(readSearchQuery('?q=%20honey%20')).toBe('honey')
    expect(readSearchQuery('?tab=todo')).toBe('')
    expect(readSearchQuery('')).toBe('')
  })

  it('un ambito sconosciuto ricade su Video', () => {
    expect(searchScope('boh' as never).id).toBe('video')
  })
})
