import { describe, expect, it } from 'vitest'
import { outcomeSummary, platformOutcomes } from '@/lib/platforms'
import { proposalActions } from '@/lib/actions'
import { statusInfo } from '@/lib/status'

describe('mappa stati', () => {
  it('traduce gli stati tecnici in etichette utente', () => {
    expect(statusInfo('pending').label).toBe('In attesa')
    expect(statusInfo('applied_all').label).toBe('Pubblicata')
    expect(statusInfo('partial').label).toBe('Parziale')
    expect(statusInfo('error').tone).toBe('error')
    expect(statusInfo('ignored').label).toBe('Ignorata')
  })

  it('non mostra mai un codice grezzo sconosciuto', () => {
    const info = statusInfo('weird_state_xyz')
    expect(info.label).not.toContain('weird')
    expect(info.label).toBe('Stato sconosciuto')
    expect(info.detail).toBe('weird_state_xyz')
  })
})

describe('esito per piattaforma', () => {
  it('calcola "Parziale (2 di 3)"', () => {
    const item = {
      eligible_platforms: ['tiktok', 'instagram', 'youtube_short'],
      last_outcomes: { tiktok: 'OK', instagram: 'OK', youtube_short: 'errore: token scaduto' },
    }
    const outcomes = platformOutcomes(item)
    expect(outcomes).toHaveLength(3)
    expect(outcomes.map((o) => o.label)).toEqual(['TikTok', 'Instagram', 'YouTube Short'])
    expect(outcomes.filter((o) => o.state === 'error')).toHaveLength(1)
    const summary = outcomeSummary(outcomes)
    expect(summary.partial).toBe(true)
    expect(summary.label).toBe('Parziale (2 di 3)')
  })

  it('senza esiti segna le piattaforme come in attesa', () => {
    const outcomes = platformOutcomes({ eligible_platforms: ['youtube'] })
    expect(outcomes[0].state).toBe('pending')
    expect(outcomeSummary(outcomes).partial).toBe(false)
  })

  it('restituisce lista vuota se la proposta non ha piattaforme', () => {
    expect(platformOutcomes({})).toEqual([])
  })
})

describe('matrice azioni per stato', () => {
  it('pending ammette approva e ignora', () => {
    const ids = proposalActions('pending', 'social').map((a) => a.id)
    expect(ids).toEqual(['approve', 'ignore'])
  })

  it('errore e parziale ammettono riprova e rimanda, non approva', () => {
    for (const status of ['error', 'partial']) {
      const actions = proposalActions(status, 'youtube')
      const ids = actions.map((a) => a.id)
      expect(ids).toContain('retry')
      expect(ids).toContain('reapprove')
      expect(ids).not.toContain('approve')
      expect(actions.every((a) => a.supported)).toBe(true)
    }
  })

  it('le mail in errore non hanno riprova o rimando (endpoint solo social/YouTube)', () => {
    expect(proposalActions('error', 'mail')).toEqual([])
    expect(proposalActions('ignored', 'unsub')).toEqual([])
  })

  it('una piattaforma in corso non conta come completata', () => {
    const outcomes = platformOutcomes({
      eligible_platforms: ['tiktok', 'instagram'],
      last_outcomes: { tiktok: 'OK', instagram: 'in corso: nuovo tentativo' },
    })
    expect(outcomes[1].state).toBe('pending')
    expect(outcomeSummary(outcomes).label).toBe('Parziale (1 di 2)')
  })

  it('ignorata ammette solo rimanda in approvazione', () => {
    expect(proposalActions('ignored', 'social').map((a) => a.id)).toEqual(['reapprove'])
  })

  it('pubblicata non ammette azioni di pubblicazione o rimando', () => {
    expect(proposalActions('applied', 'social')).toEqual([])
    expect(proposalActions('sent', 'mail')).toEqual([])
  })

  it('le reply restano in sola lettura', () => {
    expect(proposalActions('pending', 'reply')).toEqual([])
  })

  it('la mail pending dice che l’invio avviene nel prossimo job', () => {
    expect(proposalActions('pending', 'mail')[0].label).toBe('Approva (invio al prossimo job)')
  })
})
