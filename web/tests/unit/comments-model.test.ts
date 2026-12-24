import { describe, expect, it } from 'vitest'
import {
  buildCommentsQuery,
  commentAuditEvents,
  commentCan,
  commentDraftBody,
  draftSavedToast,
  mergeCommentPage,
  normalizeCommentTone,
  replyCounter,
  REPLY_MAX,
  safeExternalUrl,
  statusesForTab,
  toneLabel,
} from '@/lib/comments-model'

describe('inbox commenti: tab e query', () => {
  it('ogni tab ha i suoi stati', () => {
    expect(statusesForTab('todo')).toEqual(['pending', 'draft', 'error', 'failed'])
    expect(statusesForTab('ready')).toEqual(['approved'])
    expect(statusesForTab('sent')).toEqual(['sent'])
    expect(statusesForTab('ignored')).toEqual(['discarded', 'ignored'])
    expect(statusesForTab('spam')).toEqual(['spam'])
  })

  it('costruisce la query con stati, filtri e cursor', () => {
    const query = new URLSearchParams(
      buildCommentsQuery({
        tab: 'todo',
        platforms: ['youtube', 'tiktok'],
        channel: 'channel_a',
        category: 'hype_feedback',
        from: '2026-12-01',
        to: '2026-12-13',
        q: 'bravo grazie',
        cursor: 'abc',
        limit: 50,
      }),
    )
    expect(query.get('status')).toBe('pending,draft,error,failed')
    expect(query.get('platform')).toBe('youtube,tiktok')
    expect(query.get('channel')).toBe('channel_a')
    expect(query.get('category')).toBe('hype_feedback')
    expect(query.get('from')).toBe('2026-12-01')
    expect(query.get('to')).toBe('2026-12-13')
    expect(query.get('q')).toBe('bravo grazie')
    expect(query.get('cursor')).toBe('abc')
    expect(query.get('limit')).toBe('50')
  })

  it('non include parametri vuoti', () => {
    expect(buildCommentsQuery({ tab: 'ready' })).toBe('status=approved')
  })
})

describe('inbox commenti: azioni e bozza', () => {
  it('usa can del backend quando presente', () => {
    const item = { status: 'sent', can: { ignore: false, spam: true } }
    expect(commentCan(item, 'ignore')).toBe(false)
    expect(commentCan(item, 'spam')).toBe(true)
  })

  it('applica le regole del contratto senza can', () => {
    expect(commentCan({ status: 'pending' }, 'approve')).toBe(true)
    expect(commentCan({ status: 'approved' }, 'approve')).toBe(false)
    expect(commentCan({ status: 'sent' }, 'ignore')).toBe(false)
    expect(commentCan({ status: 'sent' }, 'draft')).toBe(false)
    expect(commentCan({ status: 'draft' }, 'draft')).toBe(true)
  })

  it('conta i caratteri e segnala lo sforamento', () => {
    expect(replyCounter('ciao')).toMatchObject({ length: 4, max: REPLY_MAX, over: false, text: `4 / ${REPLY_MAX} caratteri` })
    expect(replyCounter('x'.repeat(REPLY_MAX + 1)).over).toBe(true)
  })

  it('traduce gli eventi di audit in titoli leggibili', () => {
    const events = commentAuditEvents({
      audit_log: [{ at: '2026-12-13T10:00:00Z', action: 'approve', from: 'draft', to: 'approved', request_id: 'r1' }],
    })
    expect(events[0].title).toBe('Risposta approvata')
    expect(events[0].detail).toContain('draft → approved')
    expect(events[0].tone).toBe('ok')
  })

  it('apre come link solo URL http/https', () => {
    expect(safeExternalUrl('https://youtube.com/watch?v=1')).toBe('https://youtube.com/watch?v=1')
    expect(safeExternalUrl('http://example.com')).toBe('http://example.com/')
    expect(safeExternalUrl('javascript:alert(1)')).toBeNull()
    expect(safeExternalUrl('data:text/html,<b>x</b>')).toBeNull()
    expect(safeExternalUrl('/relativo')).toBeNull()
    expect(safeExternalUrl(undefined)).toBeNull()
  })
})

describe('inbox commenti: tono della bozza', () => {
  it('passa il tono scelto nel body del draft', () => {
    expect(commentDraftBody('  Grazie!  ', 'amichevole')).toEqual({ reply_text: 'Grazie!', tone: 'amichevole' })
  })

  it('usa auto come default e per un tono sconosciuto', () => {
    expect(commentDraftBody('ok')).toEqual({ reply_text: 'ok', tone: 'auto' })
    expect(commentDraftBody('ok', 'sarcastico').tone).toBe('auto')
  })

  it('etichetta i toni noti e ricade su Automatico', () => {
    expect(toneLabel('ironico')).toBe('Ironico')
    expect(toneLabel('boh')).toBe('Automatico')
    expect(toneLabel(undefined)).toBe('Automatico')
  })

  it('normalizza il tono dal dettaglio sui valori canonici', () => {
    for (const id of ['auto', 'amichevole', 'professionale', 'ironico', 'entusiasta'] as const) {
      expect(normalizeCommentTone(id)).toBe(id)
    }
    expect(normalizeCommentTone('sarcastico')).toBe('auto')
    expect(normalizeCommentTone(undefined)).toBe('auto')
    expect(normalizeCommentTone(null)).toBe('auto')
    expect(normalizeCommentTone('')).toBe('auto')
  })

  it('nel toast usa il tono dell’API, mai quello locale', () => {
    expect(draftSavedToast('ironico')).toBe('Bozza salvata · tono Ironico.')
    expect(draftSavedToast('auto')).toBe('Bozza salvata · tono Automatico.')
    expect(draftSavedToast(undefined)).toBe('Bozza salvata · tono non indicato.')
    expect(draftSavedToast(null)).toBe('Bozza salvata · tono non indicato.')
    expect(draftSavedToast('sarcastico')).toBe('Bozza salvata · tono non indicato.')
  })
})

describe('inbox commenti: refresh silenzioso', () => {
  it('aggiorna la prima pagina senza perdere quelle caricate con «Carica altri»', () => {
    const loaded = [
      { id: 'c1', status: 'pending' },
      { id: 'c2', status: 'pending' },
      { id: 'c3', status: 'pending' }, // arrivato dalla seconda pagina
    ]

    const merged = mergeCommentPage(loaded, [
      { id: 'c1', status: 'sent' },
      { id: 'c4', status: 'pending' },
    ])

    // c2 e c3 restano, c1 viene aggiornato, c4 si aggiunge in coda: nessun salto.
    expect(merged.map((item) => item.id)).toEqual(['c1', 'c2', 'c3', 'c4'])
    expect(merged[0].status).toBe('sent')
    expect(merged[1].status).toBe('pending')
  })

  it('confronta gli id come stringhe: il JSON può tornarli numerici', () => {
    const merged = mergeCommentPage([{ id: 42, status: 'pending' }], [{ id: '42', status: 'sent' }])
    expect(merged).toHaveLength(1)
    expect(merged[0].status).toBe('sent')
  })
})
