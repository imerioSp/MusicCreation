import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  NOTION_API_BASE,
  NotionError,
  STATS_MAX_PAGES,
  getVideo,
  queryVideos,
  videoStats,
} from '@/lib/notion-video'

const PAGE = (id: string) => ({
  id,
  last_edited_time: '2026-12-12T10:00:00.000Z',
  properties: {
    Name: { type: 'title', title: [{ plain_text: `video-${id}` }] },
    'Video ID': { type: 'rich_text', rich_text: [{ plain_text: `yt-${id}` }] },
    Canale: { type: 'select', select: { name: 'Channel B' } },
    'Stato Pubblicazione': { type: 'status', status: { name: 'Bozza' } },
  },
})

function jsonResponse(body: unknown, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: async () => body }
}

const fetchMock = vi.fn()

beforeEach(() => {
  vi.stubGlobal('fetch', fetchMock)
  process.env.NOTION_TOKEN = 'test-token'
  process.env.NOTION_DATABASE_ID = 'test-db'
  delete process.env.NOTION_DATA_SOURCE_ID
  fetchMock.mockReset()
})

afterEach(() => {
  vi.unstubAllGlobals()
  delete process.env.NOTION_TOKEN
  delete process.env.NOTION_DATABASE_ID
  delete process.env.NOTION_DATA_SOURCE_ID
})

describe('notion-video', () => {
  it('fails with 503 and a readable code when Notion is not configured', async () => {
    delete process.env.NOTION_TOKEN
    await expect(queryVideos()).rejects.toMatchObject({
      name: 'NotionError',
      code: 'notion_not_configured',
      status: 503,
    })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('maps an aborted request to notion_timeout', async () => {
    const abort = new Error('timed out')
    abort.name = 'TimeoutError'
    fetchMock.mockRejectedValueOnce(abort)

    await expect(queryVideos()).rejects.toMatchObject({ code: 'notion_timeout' })
  })

  it('maps a 401 to notion_unauthorized without leaking the token', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ message: 'unauthorized' }, 401))

    const error = await queryVideos().catch((e) => e)
    expect(error).toBeInstanceOf(NotionError)
    expect(error.code).toBe('notion_unauthorized')
    expect(error.message).toMatch(/Token Notion/)
    expect(error.message).not.toContain('test-token')
  })

  it('maps a 429 to notion_rate_limited', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({}, 429))
    await expect(queryVideos()).rejects.toMatchObject({ code: 'notion_rate_limited' })
  })

  it('sends the cursor, the page size and the auth headers', async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ results: [PAGE('a')], next_cursor: 'next-1', has_more: true }),
    )

    const list = await queryVideos({ cursor: 'cur-1', pageSize: 10 })

    expect(list.items).toHaveLength(1)
    expect(list.nextCursor).toBe('next-1')
    expect(list.hasMore).toBe(true)

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe(`${NOTION_API_BASE}/databases/test-db/query`)
    expect(init.headers.Authorization).toBe('Bearer test-token')
    expect(init.headers['Notion-Version']).toBe('2022-06-28')
    const body = JSON.parse(init.body)
    expect(body.start_cursor).toBe('cur-1')
    expect(body.page_size).toBe(10)
  })

  it('uses the data source query path when NOTION_DATA_SOURCE_ID is set', async () => {
    process.env.NOTION_DATA_SOURCE_ID = 'ds-1'
    fetchMock.mockResolvedValueOnce(jsonResponse({ results: [], has_more: false }))

    await queryVideos()

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe(`${NOTION_API_BASE}/data_sources/ds-1/query`)
    expect(init.headers['Notion-Version']).toBe('2025-09-03')
  })

  it('follows the cursor in videoStats and stops at STATS_MAX_PAGES marking truncated', async () => {
    for (let i = 0; i < STATS_MAX_PAGES; i += 1) {
      fetchMock.mockResolvedValueOnce(
        jsonResponse({ results: [PAGE(`p${i}`)], next_cursor: `next-${i}`, has_more: true }),
      )
    }

    const stats = await videoStats()

    expect(fetchMock).toHaveBeenCalledTimes(STATS_MAX_PAGES)
    expect(stats.total).toBe(STATS_MAX_PAGES)
    expect(stats.truncated).toBe(true)
    const secondBody = JSON.parse(fetchMock.mock.calls[1][1].body)
    expect(secondBody.start_cursor).toBe('next-0')
  })

  it('does not mark stats as truncated when the last page has no cursor', async () => {
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ results: [PAGE('a')], next_cursor: null, has_more: false }),
    )

    const stats = await videoStats()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(stats.truncated).toBe(false)
    expect(stats.total).toBe(1)
  })

  it('returns null when a detail page is missing', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ object: 'page' }))
    await expect(getVideo('abc')).resolves.toBeNull()
  })
})
