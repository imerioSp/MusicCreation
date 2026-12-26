import { afterEach, describe, expect, it, vi, beforeEach } from 'vitest'
// `server-only` lancia se importato fuori dal bundler server di Next: nei test lo neutralizziamo.
vi.mock('server-only', () => ({}))
describe('internal-api client contract', () => {
  beforeEach(() => { vi.resetModules(); process.env.BOT_API_BASE_URL = 'https://bot.example.com'; process.env.INTERNAL_API_SECRET = 'secret' })
  afterEach(() => { vi.unstubAllGlobals() })
  it('sends secret header on GET', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ ok: true, data: { x: 1 } }) })
    vi.stubGlobal('fetch', fetchMock)
    const { internalGet } = await import('@/lib/internal-api')
    const r = await internalGet('/api/internal/health')
    expect(r.ok).toBe(true)
    const [url, opts] = fetchMock.mock.calls[0]
    expect(url).toBe('https://bot.example.com/api/internal/health')
    expect(opts.headers['X-Internal-Secret']).toBe('secret')
  })
  it('default timeout covers slow bot mutations', async () => {
    delete process.env.INTERNAL_API_TIMEOUT_MS
    vi.resetModules()
    const { INTERNAL_API_TIMEOUT_MS } = await import('@/lib/internal-api')
    expect(INTERNAL_API_TIMEOUT_MS).toBeGreaterThanOrEqual(30_000)
  })
  it('reports a config error instead of a fake session expiry when the secret is missing', async () => {
    delete process.env.INTERNAL_API_SECRET
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const { internalGet } = await import('@/lib/internal-api')
    const r = await internalGet('/api/internal/health')
    expect(r.ok).toBe(false)
    expect(r.error).toBe('config_error:INTERNAL_API_SECRET')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('returns error on non-ok response', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: false, status: 401, json: async () => ({ ok: false, error: 'unauthorized' }) })
    vi.stubGlobal('fetch', fetchMock)
    const { internalGet } = await import('@/lib/internal-api')
    const r = await internalGet('/api/internal/health')
    expect(r.ok).toBe(false)
    expect(r.error).toBe('unauthorized')
  })

  it('fails closed without BOT_API_BASE_URL: the secret is sent nowhere', async () => {
    delete process.env.BOT_API_BASE_URL
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const { internalGet, internalPost } = await import('@/lib/internal-api')
    expect((await internalGet('/api/internal/health')).error).toBe('config_error:BOT_API_BASE_URL')
    expect((await internalPost('/api/internal/x')).error).toBe('config_error:BOT_API_BASE_URL')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("non espone mai il segreto interno in un messaggio d'errore upstream", async () => {
    const secret = process.env.INTERNAL_API_SECRET!
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 500,
      json: async () => ({ ok: false, error: `upstream failed with ${secret}` }),
    })
    vi.stubGlobal('fetch', fetchMock)
    const { internalPost } = await import('@/lib/internal-api')
    const r = await internalPost('/api/internal/youtube/proposals/audit/bulk', { action: 'apply', ids: ['p1'] })
    expect(r.ok).toBe(false)
    expect(r.error).not.toContain(secret)
    expect(r.error).toContain('[redacted]')
  })
})
