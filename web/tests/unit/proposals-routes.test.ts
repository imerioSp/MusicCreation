import { beforeEach, describe, expect, it, vi } from 'vitest'
import { NextRequest } from 'next/server'

vi.mock('@/lib/auth', () => ({ requireAdmin: vi.fn(), audit: vi.fn() }))
vi.mock('@/lib/internal-api', () => ({ internalGet: vi.fn(), internalPost: vi.fn() }))

import { requireAdmin, audit } from '@/lib/auth'
import { internalGet, internalPost } from '@/lib/internal-api'
import { GET as socialList } from '@/app/api/gui/social/proposals/route'
import { GET as youtubeList } from '@/app/api/gui/youtube/proposals/route'
import { GET as musicList } from '@/app/api/gui/music/ideas/route'
import { POST as youtubeBulk } from '@/app/api/gui/youtube/proposals/bulk/route'

const requireAdminMock = vi.mocked(requireAdmin)
const auditMock = vi.mocked(audit)
const internalGetMock = vi.mocked(internalGet)
const internalPostMock = vi.mocked(internalPost)

const url = (path: string) => new NextRequest(`http://localhost:3000${path}`)

describe('proposal list bridge routes', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    requireAdminMock.mockResolvedValue({ userId: 'u1', user: { role: 'ADMIN' } } as never)
    auditMock.mockResolvedValue(undefined)
    internalGetMock.mockResolvedValue({ ok: true, data: { items: [] } })
    internalPostMock.mockResolvedValue({ ok: true, data: { applied: 2, ignored: 0 } })
  })

  it('social: inoltra solo q, cursor e limit', async () => {
    const res = await socialList(url('/api/gui/social/proposals?q=neon&cursor=c1&limit=50&evil=1'))
    expect(res.status).toBe(200)
    expect(internalGetMock).toHaveBeenCalledWith('/api/internal/social/proposals?q=neon&cursor=c1&limit=50')
  })

  it('social: senza parametri chiama il percorso pulito', async () => {
    const res = await socialList(url('/api/gui/social/proposals'))
    expect(res.status).toBe(200)
    expect(internalGetMock).toHaveBeenCalledWith('/api/internal/social/proposals')
  })

  it('youtube: mantiene il tipo nel percorso e inoltra la ricerca', async () => {
    const res = await youtubeList(url('/api/gui/youtube/proposals?type=schedule&q=titolo&cursor=c2'))
    expect(res.status).toBe(200)
    expect(internalGetMock).toHaveBeenCalledWith('/api/internal/youtube/proposals/schedule?q=titolo&cursor=c2')
  })

  it('youtube: type predefinito audit', async () => {
    await youtubeList(url('/api/gui/youtube/proposals'))
    expect(internalGetMock).toHaveBeenCalledWith('/api/internal/youtube/proposals/audit')
  })

  it('music: inoltra q, limit e cursor', async () => {
    await musicList(url('/api/gui/music/ideas?q=honey&limit=50&cursor=c3'))
    expect(internalGetMock).toHaveBeenCalledWith('/api/internal/music/ideas?q=honey&limit=50&cursor=c3')
  })

  it('rifiuta la richiesta senza admin', async () => {
    requireAdminMock.mockResolvedValue(null)
    const res = await socialList(url('/api/gui/social/proposals'))
    expect(res.status).toBe(401)
    expect(internalGetMock).not.toHaveBeenCalled()
  })

  it('mappa un errore upstream su 502', async () => {
    internalGetMock.mockResolvedValue({ ok: false, error: 'upstream_timeout' })
    const res = await youtubeList(url('/api/gui/youtube/proposals?type=audit'))
    expect(res.status).toBe(502)
    expect((await res.json()).error).toBe('upstream_timeout')
  })
})

describe('youtube proposals bulk', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    requireAdminMock.mockResolvedValue({ userId: 'u1', user: { role: 'ADMIN' } } as never)
    auditMock.mockResolvedValue(undefined)
    internalPostMock.mockResolvedValue({ ok: true, data: { ok: true, applied: 2, ignored: 0, requested: 2 } })
  })

  const bulk = (body: unknown, type = 'audit') =>
    youtubeBulk(
      new NextRequest(`http://localhost:3000/api/gui/youtube/proposals/bulk?type=${type}`, {
        method: 'POST',
        body: JSON.stringify(body),
      }),
    )

  it('applica a tutte le proposte in attesa', async () => {
    const res = await bulk({ action: 'apply', ids: ['p1', 'p2'] })
    expect(res.status).toBe(200)
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/youtube/proposals/audit/bulk', {
      action: 'apply',
      ids: ['p1', 'p2'],
    })
  })

  it('scarta le proposte in attesa', async () => {
    internalPostMock.mockResolvedValue({ ok: true, data: { ok: true, applied: 0, ignored: 1, requested: 1 } })
    await bulk({ action: 'ignore', ids: ['p1'] })
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/youtube/proposals/audit/bulk', {
      action: 'ignore',
      ids: ['p1'],
    })
  })

  it('rifiuta una lista di id vuota', async () => {
    const res = await bulk({ action: 'ignore', ids: [] })
    expect(res.status).toBe(400)
    expect(internalPostMock).not.toHaveBeenCalled()
  })

  it('filtra gli id non stringa prima di inoltrare', async () => {
    await bulk({ action: 'apply', ids: ['p1', 42, null, '  ', 'p2'] })
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/youtube/proposals/audit/bulk', {
      action: 'apply',
      ids: ['p1', 'p2'],
    })
  })

  it('spezza oltre 20 id in blocchi da 20 e somma gli esiti', async () => {
    internalPostMock.mockImplementation(async (_path, body: any) => ({
      ok: true,
      data: { ok: true, applied: body.ids.length, ignored: 0, requested: body.ids.length },
    }))
    const ids = Array.from({ length: 45 }, (_, i) => `p${i}`)
    const res = await bulk({ action: 'apply', ids })
    expect(res.status).toBe(200)
    expect((await res.json()).data).toMatchObject({ ok: true, applied: 45, ignored: 0, requested: 45 })
    const calls = internalPostMock.mock.calls.map(([, body]) => (body as { ids: string[] }).ids.length)
    expect(calls).toEqual([20, 20, 5])
  })

  it('a metà errore riporta l’esito parziale senza 502', async () => {
    internalPostMock
      .mockResolvedValueOnce({ ok: true, data: { ok: true, applied: 18, ignored: 0, requested: 20 } })
      .mockResolvedValueOnce({ ok: false, error: 'upstream_timeout' })
    const ids = Array.from({ length: 21 }, (_, i) => `p${i}`)
    const res = await bulk({ action: 'apply', ids })
    expect(res.status).toBe(200)
    expect((await res.json()).data).toMatchObject({ ok: false, error: 'upstream_timeout', applied: 18, requested: 21 })
    expect(internalPostMock).toHaveBeenCalledTimes(2)
  })

  it('registra nell’audit i conteggi reali', async () => {
    await bulk({ action: 'apply', ids: ['p1', 'p2'] })
    expect(auditMock).toHaveBeenCalledWith(
      'youtube_audit_bulk_apply',
      'youtube_proposal_bulk',
      undefined,
      { kind: 'audit', action: 'apply', count: 2, applied: 2, ignored: 0 },
      'u1',
    )
  })

  it('rifiuta unazione non valida', async () => {
    const res = await youtubeBulk(
      new NextRequest('http://localhost:3000/api/gui/youtube/proposals/bulk?type=audit', {
        method: 'POST',
        body: JSON.stringify({ action: 'delete', ids: ['p1'] }),
      }),
    )
    expect(res.status).toBe(400)
    expect(internalPostMock).not.toHaveBeenCalled()
  })

  it('rifiuta il tipo non valido', async () => {
    const res = await youtubeBulk(
      new NextRequest('http://localhost:3000/api/gui/youtube/proposals/bulk?type=foo', {
        method: 'POST',
        body: JSON.stringify({ action: 'apply', ids: ['p1'] }),
      }),
    )
    expect(res.status).toBe(400)
    expect(internalPostMock).not.toHaveBeenCalled()
  })

  it('rifiuta senza admin', async () => {
    requireAdminMock.mockResolvedValueOnce(null)
    const res = await youtubeBulk(
      new NextRequest('http://localhost:3000/api/gui/youtube/proposals/bulk?type=audit', {
        method: 'POST',
        body: JSON.stringify({ action: 'apply', ids: ['p1'] }),
      }),
    )
    expect(res.status).toBe(401)
    expect(internalPostMock).not.toHaveBeenCalled()
  })

  it('mappa un errore upstream su 502', async () => {
    internalPostMock.mockResolvedValue({ ok: false, error: 'upstream_timeout' })
    const res = await youtubeBulk(
      new NextRequest('http://localhost:3000/api/gui/youtube/proposals/bulk?type=audit', {
        method: 'POST',
        body: JSON.stringify({ action: 'apply', ids: ['p1'] }),
      }),
    )
    expect(res.status).toBe(502)
    expect((await res.json()).error).toBe('upstream_timeout')
  })

  it('mappa un errore di validazione upstream su 400, non 502', async () => {
    internalPostMock.mockResolvedValue({ ok: false, error: 'too_many_ids:20' })
    const res = await bulk({ action: 'apply', ids: ['p1'] })
    expect(res.status).toBe(400)
    expect((await res.json()).error).toBe('too_many_ids:20')
  })

  it('non restituisce mai il segreto interno nella risposta', async () => {
    process.env.INTERNAL_API_SECRET = 'super-secret-value'
    try {
      const res = await bulk({ action: 'apply', ids: ['p1'] })
      expect(await res.text()).not.toContain('super-secret-value')
    } finally {
      delete process.env.INTERNAL_API_SECRET
    }
  })
})
