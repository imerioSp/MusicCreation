import { describe, expect, it } from 'vitest'
import { flowLink, proposalFollowUp } from '@/lib/flow'

describe('ciclo creazione → proposta → release → pubblicazione', () => {
  it('ogni fase punta alla pagina che la mostra', () => {
    expect(flowLink('creation').href).toBe('/music')
    expect(flowLink('proposal').href).toBe('/proposals')
    expect(flowLink('release').href).toBe('/releases')
    expect(flowLink('publication').href).toBe('/youtube')
  })

  it('una proposta musicale porta alla release', () => {
    expect(proposalFollowUp('music')).toMatchObject({ href: '/releases', phase: 'release' })
  })

  it('YouTube e social portano alla pubblicazione', () => {
    expect(proposalFollowUp('youtube').href).toBe('/youtube')
    expect(proposalFollowUp('social').href).toBe('/social')
  })

  it('le risposte restano nei commenti', () => {
    expect(proposalFollowUp('reply').href).toBe('/comments')
  })
})
