import { beforeEach, describe, expect, it, vi } from 'vitest'
import { NextRequest } from 'next/server'

vi.mock('@/lib/auth', () => ({ requireAdmin: vi.fn(), audit: vi.fn() }))
vi.mock('@/lib/internal-api', () => ({ internalGet: vi.fn(), internalPost: vi.fn() }))

import { requireAdmin, audit } from '@/lib/auth'
import { internalGet, internalPost } from '@/lib/internal-api'
import { GET as listGet } from '@/app/api/gui/comments/route'
import { GET as detailGet } from '@/app/api/gui/comments/[id]/route'
import { POST as actionPost } from '@/app/api/gui/comments/[id]/[action]/route'
import { POST as socialActionPost } from '@/app/api/gui/social/proposals/[id]/[action]/route'
import { POST as youtubeActionPost } from '@/app/api/gui/youtube/proposals/[id]/[action]/route'

const requireAdminMock = vi.mocked(requireAdmin)
const internalGetMock = vi.mocked(internalGet)
const internalPostMock = vi.mocked(internalPost)

function post(path: string, body: unknown) {
  return new NextRequest(`http://localhost:3000${path}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  })
}

describe('comments GUI bridge routes', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    requireAdminMock.mockResolvedValue({ userId: 'u1', user: { role: 'ADMIN' } } as never)
  })

  it('rejects an unauthenticated list', async () => {
    requireAdminMock.mockResolvedValue(null)
    const res = await listGet(new NextRequest('http://localhost:3000/api/gui/comments'))
    expect(res.status).toBe(401)
    expect(internalGetMock).not.toHaveBeenCalled()
  })

  it('forwards only known filters to the bot', async () => {
    internalGetMock.mockResolvedValue({ ok: true, data: { items: [] } })
    const res = await listGet(new NextRequest('http://localhost:3000/api/gui/comments?platform=youtube&status=pending&cursor=abc&evil=1'))
    expect(res.status).toBe(200)
    expect(internalGetMock).toHaveBeenCalledWith('/api/internal/comments?platform=youtube&status=pending&cursor=abc')
  })

  it('maps an upstream list failure to 502', async () => {
    internalGetMock.mockResolvedValue({ ok: false, error: 'upstream_timeout' })
    const res = await listGet(new NextRequest('http://localhost:3000/api/gui/comments'))
    expect(res.status).toBe(502)
    expect((await res.json()).error).toBe('upstream_timeout')
  })

  it('encodes the comment id in the detail route', async () => {
    internalGetMock.mockResolvedValue({ ok: true, data: { id: 'c/1' } })
    const res = await detailGet(new NextRequest('http://localhost:3000/api/gui/comments/c%2F1'), { params: Promise.resolve({ id: 'c/1' }) })
    expect(res.status).toBe(200)
    expect(internalGetMock).toHaveBeenCalledWith('/api/internal/comments/c%2F1')
  })

  it('rejects an unknown action before calling the bot', async () => {
    const res = await actionPost(post('/api/gui/comments/c1/publish', {}), { params: Promise.resolve({ id: 'c1', action: 'publish' }) })
    expect(res.status).toBe(400)
    expect(internalPostMock).not.toHaveBeenCalled()
  })

  it('rejects an empty draft before calling the bot', async () => {
    const res = await actionPost(post('/api/gui/comments/c1/draft', { reply_text: '' }), { params: Promise.resolve({ id: 'c1', action: 'draft' }) })
    expect(res.status).toBe(400)
    expect(internalPostMock).not.toHaveBeenCalled()
  })

  it('forwards a valid draft and audits it', async () => {
    internalPostMock.mockResolvedValue({ ok: true, data: { status: 'draft' } })
    const res = await actionPost(post('/api/gui/comments/c1/draft', { reply_text: 'Grazie!' }), { params: Promise.resolve({ id: 'c1', action: 'draft' }) })
    expect(res.status).toBe(200)
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/comments/c1/draft', { reply_text: 'Grazie!' })
    expect(audit).toHaveBeenCalled()
  })

  it('forwards the draft tone to the bot', async () => {
    internalPostMock.mockResolvedValue({ ok: true, data: { status: 'draft', tone: 'amichevole' } })
    const res = await actionPost(post('/api/gui/comments/c1/draft', { reply_text: 'Grazie!', tone: 'amichevole' }), { params: Promise.resolve({ id: 'c1', action: 'draft' }) })
    expect(res.status).toBe(200)
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/comments/c1/draft', { reply_text: 'Grazie!', tone: 'amichevole' })
  })

  it('forwards the explicit auto tone, the UI default', async () => {
    internalPostMock.mockResolvedValue({ ok: true, data: { status: 'draft', tone: 'auto' } })
    const res = await actionPost(post('/api/gui/comments/c1/draft', { reply_text: 'Grazie!', tone: 'auto' }), { params: Promise.resolve({ id: 'c1', action: 'draft' }) })
    expect(res.status).toBe(200)
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/comments/c1/draft', { reply_text: 'Grazie!', tone: 'auto' })
  })

  it('rejects an unknown draft tone before calling the bot', async () => {
    const res = await actionPost(post('/api/gui/comments/c1/draft', { reply_text: 'Grazie!', tone: 'sarcastico' }), { params: Promise.resolve({ id: 'c1', action: 'draft' }) })
    expect(res.status).toBe(400)
    expect(internalPostMock).not.toHaveBeenCalled()
  })

  it('forwards approve with an empty body and audits it', async () => {
    internalPostMock.mockResolvedValue({ ok: true, data: { status: 'approved' } })
    const res = await actionPost(post('/api/gui/comments/c1/approve', {}), { params: Promise.resolve({ id: 'c1', action: 'approve' }) })
    expect(res.status).toBe(200)
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/comments/c1/approve', {})
    expect(audit).toHaveBeenCalledWith('comment_approve', 'comment_reply', 'c1', undefined, 'u1')
  })

  it('forwards the reapprove note to the social bridge', async () => {
    internalPostMock.mockResolvedValue({ ok: true, data: { status: 'pending' } })
    const res = await socialActionPost(post('/api/gui/social/proposals/p1/reapprove', { note: 'caption corretta' }), { params: Promise.resolve({ id: 'p1', action: 'reapprove' }) })
    expect(res.status).toBe(200)
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/social/proposals/p1/reapprove', { note: 'caption corretta' })
  })

  it('forwards the reapprove note to the youtube bridge with the kind', async () => {
    internalPostMock.mockResolvedValue({ ok: true, data: { status: 'pending' } })
    const res = await youtubeActionPost(post('/api/gui/youtube/proposals/y1/reapprove?type=schedule', { note: 'riprova' }), { params: Promise.resolve({ id: 'y1', action: 'reapprove' }) })
    expect(res.status).toBe(200)
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/youtube/proposals/schedule/y1/reapprove', { note: 'riprova' })
  })

  it('rejects an overlong reapprove note before calling the bot', async () => {
    const res = await socialActionPost(post('/api/gui/social/proposals/p1/reapprove', { note: 'x'.repeat(501) }), { params: Promise.resolve({ id: 'p1', action: 'reapprove' }) })
    expect(res.status).toBe(400)
    expect(internalPostMock).not.toHaveBeenCalled()
  })

  it('maps an upstream action failure to 502 without auditing', async () => {
    internalPostMock.mockResolvedValue({ ok: false, error: 'dispatch_failed' })
    const res = await actionPost(post('/api/gui/comments/c1/approve', {}), { params: Promise.resolve({ id: 'c1', action: 'approve' }) })
    expect(res.status).toBe(502)
    expect(audit).not.toHaveBeenCalled()
  })
})
