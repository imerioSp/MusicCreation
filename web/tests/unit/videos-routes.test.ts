import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/auth', () => ({ requireAdmin: vi.fn() }))
vi.mock('@/lib/notion-video', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/notion-video')>()
  return { ...actual, queryVideos: vi.fn(), getVideo: vi.fn(), videoStats: vi.fn() }
})

import { requireAdmin } from '@/lib/auth'
import { NotionError, getVideo, queryVideos, videoStats } from '@/lib/notion-video'
import { GET as listVideos } from '@/app/api/gui/videos/route'
import { GET as getVideoRoute } from '@/app/api/gui/videos/[id]/route'
import { GET as getStats } from '@/app/api/gui/videos/stats/route'

const requireAdminMock = vi.mocked(requireAdmin)
const queryVideosMock = vi.mocked(queryVideos)
const getVideoMock = vi.mocked(getVideo)
const videoStatsMock = vi.mocked(videoStats)

const PAGE_ID = '12345678-1234-1234-1234-123456789abc'

function ctx(id: string) {
  return { params: Promise.resolve({ id }) }
}

describe('video GUI routes', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    requireAdminMock.mockResolvedValue({ userId: 'u1', user: { role: 'ADMIN' } } as never)
  })

  it('rejects an unauthenticated list request', async () => {
    requireAdminMock.mockResolvedValue(null)
    const res = await listVideos(new Request('http://localhost/api/gui/videos'))
    expect(res.status).toBe(401)
    expect(queryVideosMock).not.toHaveBeenCalled()
  })

  it('passes validated filters to the adapter', async () => {
    queryVideosMock.mockResolvedValue({ items: [], nextCursor: null, hasMore: false })
    const res = await listVideos(new Request('http://localhost/api/gui/videos?canale=channel_a&lingua=it&stato=Bozza&q=test&limit=10'))
    expect(res.status).toBe(200)
    expect(queryVideosMock).toHaveBeenCalledWith({ channel: 'channel_a', language: 'it', status: 'Bozza', query: 'test', cursor: undefined, pageSize: 10 })
  })

  it('maps a missing Notion configuration to 503', async () => {
    queryVideosMock.mockRejectedValue(new NotionError('notion_not_configured', 'no config', 503))
    const res = await listVideos(new Request('http://localhost/api/gui/videos'))
    expect(res.status).toBe(503)
    expect((await res.json()).error).toBe('notion_not_configured')
  })

  it('maps an upstream Notion failure to 502', async () => {
    queryVideosMock.mockRejectedValue(new NotionError('notion_unreachable', 'down'))
    const res = await listVideos(new Request('http://localhost/api/gui/videos'))
    expect(res.status).toBe(502)
  })

  it('rejects a malformed detail id before calling Notion', async () => {
    const res = await getVideoRoute(new Request('http://localhost/api/gui/videos/x'), ctx('not-an-id'))
    expect(res.status).toBe(400)
    expect(getVideoMock).not.toHaveBeenCalled()
  })

  it('returns 404 when the video does not exist', async () => {
    getVideoMock.mockResolvedValue(null)
    const res = await getVideoRoute(new Request(`http://localhost/api/gui/videos/${PAGE_ID}`), ctx(PAGE_ID))
    expect(res.status).toBe(404)
  })

  it('returns the video detail', async () => {
    getVideoMock.mockResolvedValue({ id: PAGE_ID, name: 'v1' } as never)
    const res = await getVideoRoute(new Request(`http://localhost/api/gui/videos/${PAGE_ID}`), ctx(PAGE_ID))
    expect(res.status).toBe(200)
    expect((await res.json()).data).toMatchObject({ id: PAGE_ID, name: 'v1' })
  })

  it('returns dashboard counters', async () => {
    videoStatsMock.mockResolvedValue({ total: 2, truncated: false, byChannel: { channel_a: 2 }, byPublicationStatus: { Bozza: 2 }, updatedAt: 'now' })
    const res = await getStats()
    expect(res.status).toBe(200)
    expect((await res.json()).data.total).toBe(2)
  })

  it('rejects unauthenticated counters', async () => {
    requireAdminMock.mockResolvedValue(null)
    const res = await getStats()
    expect(res.status).toBe(401)
    expect(videoStatsMock).not.toHaveBeenCalled()
  })
})
