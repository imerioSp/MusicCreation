import { describe, expect, it } from 'vitest'
import { outcomeSummary, platformOutcomes, retryPlatforms } from '@/lib/platforms'
import { proposalActions } from '@/lib/actions'
import { proposalSteps, statusInfo } from '@/lib/status'

describe('mappa stati', () => {
  it('traduce gli stati tecnici in etichette utente', () => {
    expect(statusInfo('pending').label).toBe('In attesa')
    expect(statusInfo('applied_all').label).toBe('Pubblicata')
    expect(statusInfo('partial').label).toBe('Parziale')
    expect(statusInfo('error').tone).toBe('error')
    expect(statusInfo('ignored').label).toBe('Ignorata')
  })

  it('usa la stessa etichetta per ignored, discarded e rejected', () => {
    for (const status of ['ignored', 'discarded', 'rejected']) {
      expect(statusInfo(status).label).toBe('Ignorata')
    }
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

  it('riepiloga tutte OK, tutte KO e caso misto', () => {
    const allOk = platformOutcomes({
      eligible_platforms: ['tiktok', 'instagram'],
      last_outcomes: { tiktok: 'OK', instagram: 'OK' },
    })
    expect(outcomeSummary(allOk)).toMatchObject({ done: 2, failed: 0, partial: false, label: 'Completata (2 di 2)', tone: 'ok' })

    const allKo = platformOutcomes({
      eligible_platforms: ['tiktok', 'instagram'],
      last_outcomes: { tiktok: 'errore: token', instagram: 'errore: timeout' },
    })
    expect(outcomeSummary(allKo)).toMatchObject({ done: 0, failed: 2, partial: false, label: 'Fallita (0 di 2)', tone: 'error' })

    const mixed = platformOutcomes({
      eligible_platforms: ['tiktok', 'instagram'],
      last_outcomes: { tiktok: 'OK', instagram: 'errore: token' },
    })
    expect(outcomeSummary(mixed)).toMatchObject({ done: 1, failed: 1, partial: true, label: 'Parziale (1 di 2)', tone: 'pending' })
  })

  it('il retry reinvia solo le piattaforme in errore', () => {
    const mixed = platformOutcomes({
      eligible_platforms: ['tiktok', 'instagram', 'youtube_short'],
      last_outcomes: { tiktok: 'OK', instagram: 'errore: token', youtube_short: 'OK' },
    })
    expect(retryPlatforms(mixed)).toEqual(['instagram'])

    const allKo = platformOutcomes({
      eligible_platforms: ['tiktok', 'instagram'],
      last_outcomes: { tiktok: 'errore', instagram: 'errore' },
    })
    expect(retryPlatforms(allKo)).toEqual(['tiktok', 'instagram'])

    const allOk = platformOutcomes({
      eligible_platforms: ['tiktok', 'instagram'],
      last_outcomes: { tiktok: 'OK', instagram: 'OK' },
    })
    expect(retryPlatforms(allOk)).toEqual([])
  })
})

describe('stepper del dettaglio proposta', () => {
  it('mostra Parziale sull’ultimo passo con etichetta e stato dedicati', () => {
    const steps = proposalSteps('partial')
    expect(steps.map((s) => s.label)).toEqual(['In attesa', 'Approvata', 'Parziale'])
    expect(steps.map((s) => s.state)).toEqual(['done', 'done', 'partial'])
    expect(steps[2].icon).toBe('◐')
    expect(statusInfo('partial').label).toBe('Parziale')
  })

  it('applied_with_errors resta Parziale, non Errore', () => {
    expect(statusInfo('applied_with_errors').label).toBe('Parziale')
    const steps = proposalSteps('applied_with_errors')
    expect(steps.map((s) => s.state)).toEqual(['done', 'done', 'partial'])
    expect(steps[2].label).toBe('Parziale')
  })

  it('distingue Errore, Pubblicata, Approvata e In attesa', () => {
    const errorSteps = proposalSteps('error')
    expect(errorSteps[errorSteps.length - 1]).toMatchObject({ label: 'Errore in pubblicazione', state: 'error' })
    expect(proposalSteps('applied_all').map((s) => s.state)).toEqual(['done', 'done', 'done'])
    expect(proposalSteps('approved').map((s) => s.state)).toEqual(['done', 'now', 'todo'])
    expect(proposalSteps('pending').map((s) => s.state)).toEqual(['now', 'todo', 'todo'])
  })

  it('gli stati chiusi non hanno stepper di pubblicazione', () => {
    for (const status of ['ignored', 'rejected', 'spam', 'discarded']) {
      expect(proposalSteps(status)).toEqual([])
    }
  })
})

describe('matrice azioni per stato', () => {
  it('pending ammette approva e ignora', () => {
    const ids = proposalActions('pending', 'social').map((a) => a.id)
    expect(ids).toEqual(['approve', 'ignore'])
  })

  it('l’azione di scarto si chiama sempre «Ignora»', () => {
    for (const kind of ['mail', 'unsub', 'social', 'youtube', 'music'] as const) {
      const ignore = proposalActions('pending', kind).find((a) => a.id === 'ignore')
      expect(ignore?.label).toBe('Ignora')
    }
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
