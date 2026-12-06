import { describe, expect, it, vi, beforeEach } from 'vitest'
describe('internal-api client contract', () => {
  beforeEach(() => { vi.resetModules(); process.env.BOT_API_BASE_URL = 'https://bot.example.com'; process.env.INTERNAL_API_SECRET = 'secret' })
  it('sends secret header on GET', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ ok: true, data: { x: 1 } }) })
    // @ts-ignore
    global.fetch = fetchMock
    const { internalGet } = await import('@/lib/internal-api')
    const r = await internalGet('/api/internal/health')
    expect(r.ok).toBe(true)
    const [url, opts] = fetchMock.mock.calls[0]
    expect(url).toBe('https://bot.example.com/api/internal/health')
    expect(opts.headers['X-Internal-Secret']).toBe('secret')
  })
  it('returns error on non-ok response', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: false, status: 401, json: async () => ({ ok: false, error: 'unauthorized' }) })
    // @ts-ignore
    global.fetch = fetchMock
    const { internalGet } = await import('@/lib/internal-api')
    const r = await internalGet('/api/internal/health')
    expect(r.ok).toBe(false)
    expect(r.error).toBe('unauthorized')
  })
})
