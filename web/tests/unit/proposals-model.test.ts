import { describe, expect, it } from 'vitest'
import {
  filterProposals,
  isArchived,
  mergeProposalPage,
  mergeProposals,
  normalizeProposal,
  normalizeProposals,
  proposalBucketCounts,
  sortProposals,
  statusBucket,
} from '@/lib/proposals-model'

describe('proposte: stati e archivio', () => {
  it('classifica gli stati nei gruppi della UI', () => {
    expect(statusBucket('pending')).toBe('pending')
    expect(statusBucket('approved')).toBe('approved')
    expect(statusBucket('applied_all')).toBe('applied')
    expect(statusBucket('sent')).toBe('applied')
    expect(statusBucket('error')).toBe('error')
    expect(statusBucket('partial')).toBe('error')
    expect(statusBucket('ignored')).toBe('ignored')
  })

  it('archivia solo gli stati terminali e mai l’errore', () => {
    expect(isArchived('applied_all')).toBe(true)
    expect(isArchived('sent')).toBe(true)
    expect(isArchived('ignored')).toBe(true)
    expect(isArchived('error')).toBe(false)
    expect(isArchived('applied_with_errors')).toBe(false)
    expect(isArchived('pending')).toBe(false)
  })
})

describe('proposte: normalizzazione e filtri', () => {
  const social = normalizeProposal('social', {
    id: 's1',
    title: 'Honey Butter Chips',
    status: 'pending',
    channel: 'channel_a',
    eligible_platforms: ['tiktok'],
    created_at: '2026-12-10T10:00:00Z',
  })
  const youtube = normalizeProposal('youtube', {
    id: 'y1',
    title: 'Titolo audit',
    status: 'applied_all',
    channel: 'channel_b',
    created_at: '2026-12-09T10:00:00Z',
  }, { typeLabel: 'Audit', ytType: 'audit' })
  const mail = normalizeProposals('mail', {
    mails: [{ id: 'm1', subject: 'Mail curatore', status: 'approved', to_email: 'a@b.c' }],
    unsubs: [{ id: 'u1', sender_name: 'Wizz Air', status: 'pending' }],
  })

  it('normalizza id, tipo, piattaforma e canale', () => {
    expect(social.key).toBe('social::s1')
    expect(social.platform).toBe('tiktok')
    expect(social.channel).toBe('channel_a')
    expect(youtube.archived).toBe(true)
    expect(youtube.ytType).toBe('audit')
    expect(mail).toHaveLength(2)
    expect(mail[0].kind).toBe('mail')
    expect(mail[1].kind).toBe('unsub')
    expect(mail[1].title).toContain('Wizz Air')
  })

  it('nasconde l’archivio di default e lo mostra solo su richiesta', () => {
    const all = [social, youtube]
    expect(filterProposals(all).map((item) => item.key)).toEqual(['social::s1'])
    expect(filterProposals(all, { archiveOnly: true }).map((item) => item.key)).toEqual(['youtube:Audit:y1'])
  })

  it('filtra per gruppo di stato e per testo', () => {
    expect(filterProposals([social, youtube], { buckets: ['applied'] })).toEqual([])
    expect(filterProposals([social, youtube], { buckets: ['applied'], archiveOnly: true })).toHaveLength(1)
    expect(filterProposals([social], { query: 'honey' })).toHaveLength(1)
    expect(filterProposals([social], { query: 'inesistente' })).toEqual([])
    expect(filterProposals([social], { query: 'in attesa' })).toHaveLength(1)
  })

  it('ordina per data decrescente', () => {
    expect(sortProposals([youtube, social]).map((item) => item.id)).toEqual(['s1', 'y1'])
  })

  it('conteggia i chip sullo stesso insieme visibile: archivio escluso di default', () => {
    const all = [social, youtube]
    const visible = proposalBucketCounts(all)
    expect(visible.pending).toBe(1)
    expect(visible.applied).toBe(0)
    // Con Archivio attivo il chip non può mostrare N>0 mentre la lista è vuota.
    const archived = proposalBucketCounts(all, { archiveOnly: true })
    expect(archived.pending).toBe(0)
    expect(archived.applied).toBe(1)
    expect(filterProposals(all, { buckets: ['applied'] })).toEqual([])
  })

  it('i conteggi seguono il testo cercato ma non il filtro per gruppo', () => {
    const counts = proposalBucketCounts([social, youtube], { query: 'honey' })
    expect(counts.pending).toBe(1)
    expect(counts.applied).toBe(0)
    // Il chip attivo non azzera gli altri: il filtro per gruppo non entra nel conteggio.
    expect(proposalBucketCounts([social, youtube], { query: '' }).pending).toBe(1)
  })

  it('unisce le pagine successive senza duplicati, tenendo la versione più recente', () => {
    const updated = normalizeProposal('social', {
      id: 's1',
      title: 'Honey Butter Chips',
      status: 'approved',
      channel: 'channel_a',
      created_at: '2026-12-10T10:00:00Z',
    })
    const merged = mergeProposals([social, youtube], [social, updated])
    expect(merged).toHaveLength(2)
    expect(merged.find((item) => item.key === social.key)?.status).toBe('approved')
    expect(merged.find((item) => item.key === youtube.key)?.status).toBe('applied_all')
  })
})

describe('proposte: refresh silenzioso', () => {
  const proposal = (id: string, status: string) =>
    normalizeProposal('social', {
      id,
      title: `Proposta ${id}`,
      status,
      channel: 'channel_a',
      created_at: '2026-12-10T10:00:00Z',
    })

  it('aggiorna la prima pagina e scarta le proposte sparite dal backend', () => {
    const p1 = proposal('p1', 'pending')
    const p2 = proposal('p2', 'pending')
    const freshP1 = proposal('p1', 'approved')
    const p3 = proposal('p3', 'pending')

    const merged = mergeProposalPage([p1, p2], [freshP1, p3])

    // p2 non è più nella prima pagina (archiviata/eliminata), p3 è nuova.
    expect(merged.map((item) => item.key)).toEqual([p1.key, p3.key])
    expect(merged.find((item) => item.key === p1.key)?.status).toBe('approved')
  })

  it('conserva le proposte arrivate con «Carica altri»', () => {
    const p1 = proposal('p1', 'pending')
    const extra = proposal('x1', 'applied_all')
    const freshP1 = proposal('p1', 'approved')

    const merged = mergeProposalPage([p1, extra], [freshP1], new Set([extra.key]))

    expect(merged.map((item) => item.key)).toEqual([p1.key, extra.key])
    expect(merged.find((item) => item.key === p1.key)?.status).toBe('approved')
  })
})
