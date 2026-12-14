import { beforeEach, describe, expect, it, vi } from 'vitest'
import { NextRequest } from 'next/server'

vi.mock('@/lib/auth', () => ({ requireAdmin: vi.fn() }))
vi.mock('@/lib/internal-api', () => ({ internalGet: vi.fn() }))

import { requireAdmin } from '@/lib/auth'
import { internalGet } from '@/lib/internal-api'
import { GET as socialList } from '@/app/api/gui/social/proposals/route'
import { GET as youtubeList } from '@/app/api/gui/youtube/proposals/route'
import { GET as musicList } from '@/app/api/gui/music/ideas/route'

const requireAdminMock = vi.mocked(requireAdmin)
const internalGetMock = vi.mocked(internalGet)

const url = (path: string) => new NextRequest(`http://localhost:3000${path}`)

describe('proposal list bridge routes', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    requireAdminMock.mockResolvedValue({ userId: 'u1', user: { role: 'ADMIN' } } as never)
    internalGetMock.mockResolvedValue({ ok: true, data: { items: [] } })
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
