import { describe, expect, it } from 'vitest'
import { SEARCH_SCOPES, buildSearchHref, readSearchQuery, searchScope, withSearchQuery } from '@/lib/global-search'

describe('ricerca globale', () => {
  it('mantiene Video come primo ambito e comportamento storico', () => {
    expect(SEARCH_SCOPES[0].id).toBe('video')
    expect(buildSearchHref('video', 'spotify')).toBe('/videos?q=spotify')
  })

  it('apre Commenti e Proposte con il parametro q', () => {
    expect(buildSearchHref('comments', 'luca')).toBe('/comments?q=luca')
    expect(buildSearchHref('proposals', 'neon nights')).toBe('/proposals?q=neon%20nights')
  })

  it('copre anche le sezioni aggiunte alla navigazione', () => {
    expect(SEARCH_SCOPES.map((entry) => entry.id)).toEqual([
      'video',
      'comments',
      'proposals',
      'music',
      'releases',
      'social',
      'youtube',
      'mail',
    ])
    expect(buildSearchHref('music', 'luna')).toBe('/music?q=luna')
    expect(buildSearchHref('releases', 'ep')).toBe('/releases?q=ep')
    expect(buildSearchHref('social', 'tiktok')).toBe('/social?q=tiktok')
    expect(buildSearchHref('youtube', 'short')).toBe('/youtube?q=short')
    expect(buildSearchHref('mail', 'fattura')).toBe('/mail?q=fattura')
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

  it('aggiorna q nell’URL mantenendo gli altri parametri, e la rimuove se vuota', () => {
    expect(withSearchQuery('comments', '?tab=todo', ' luca ')).toBe('/comments?tab=todo&q=luca')
    expect(withSearchQuery('proposals', '?q=vecchia&x=1', '')).toBe('/proposals?x=1')
    expect(withSearchQuery('video', '', '')).toBe('/videos')
  })

  it('una query vuota riporta alla pagina base: la ricerca applicata viene pulita', () => {
    for (const entry of SEARCH_SCOPES) {
      expect(buildSearchHref(entry.id, '   ')).toBe(entry.path)
    }
  })

  it('un ambito sconosciuto ricade su Video', () => {
    expect(searchScope('boh' as never).id).toBe('video')
  })
})
