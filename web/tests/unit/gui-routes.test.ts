import { beforeEach, describe, expect, it, vi } from 'vitest'
import { NextRequest } from 'next/server'

vi.mock('@/lib/auth', () => ({ requireAdmin: vi.fn(), audit: vi.fn() }))
vi.mock('@/lib/internal-api', () => ({ internalGet: vi.fn(), internalPost: vi.fn() }))

import { requireAdmin, audit } from '@/lib/auth'
import { internalPost } from '@/lib/internal-api'
import { POST as generatePost } from '@/app/api/gui/music/generate/route'
import { POST as launchPost } from '@/app/api/gui/releases/[id]/launch/route'

const requireAdminMock = vi.mocked(requireAdmin)
const internalPostMock = vi.mocked(internalPost)

function post(path: string, body: unknown) {
  return new NextRequest(`http://localhost:3000${path}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  })
}

describe('GUI bridge routes', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    requireAdminMock.mockResolvedValue({ userId: 'u1', user: { role: 'ADMIN' } } as never)
  })

  it('rejects an unauthenticated generate request', async () => {
    requireAdminMock.mockResolvedValue(null)
    const res = await generatePost(post('/api/gui/music/generate', { prompt: 'beat' }))
    expect(res.status).toBe(401)
    expect(internalPostMock).not.toHaveBeenCalled()
  })

  it('rejects an invalid generate body before calling the bot', async () => {
    const res = await generatePost(post('/api/gui/music/generate', { prompt: '' }))
    expect(res.status).toBe(400)
    expect(internalPostMock).not.toHaveBeenCalled()
  })

  it('maps an upstream failure to 502 and does not audit success', async () => {
    internalPostMock.mockResolvedValue({ ok: false, error: 'upstream_timeout' })
    const res = await generatePost(post('/api/gui/music/generate', { prompt: 'beat' }))
    expect(res.status).toBe(502)
    expect((await res.json()).error).toBe('upstream_timeout')
    expect(audit).not.toHaveBeenCalled()
  })

  it('proxies a successful generate and audits it', async () => {
    internalPostMock.mockResolvedValue({ ok: true, data: { job: 'j1' } })
    const res = await generatePost(post('/api/gui/music/generate', { prompt: 'beat' }))
    expect(res.status).toBe(200)
    expect((await res.json()).data).toEqual({ job: 'j1' })
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/music/generate', { prompt: 'beat' })
    expect(audit).toHaveBeenCalled()
  })

  it('encodes the release id and maps a failed launch to 502', async () => {
    internalPostMock.mockResolvedValue({ ok: false, error: 'dispatch_failed' })
    const res = await launchPost(post('/api/gui/releases/x/launch', {}), { params: Promise.resolve({ id: 'rel 1/2' }) })
    expect(res.status).toBe(502)
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/releases/rel%201%2F2/launch', {})
  })

  it('returns the launch result on success', async () => {
    internalPostMock.mockResolvedValue({ ok: true, data: { launched: true } })
    const res = await launchPost(post('/api/gui/releases/x/launch', {}), { params: Promise.resolve({ id: 'rel_1' }) })
    expect(res.status).toBe(200)
    expect((await res.json()).data).toEqual({ launched: true })
  })
})
