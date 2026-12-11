import { beforeEach, describe, expect, it, vi } from 'vitest'
import { NextRequest } from 'next/server'

const { authMock } = vi.hoisted(() => ({
  authMock: { verifyPassword: vi.fn(), createSession: vi.fn(), audit: vi.fn() },
}))
vi.mock('@/lib/auth', () => authMock)

function loginRequest(password: unknown, ip = '198.51.100.1') {
  return new NextRequest('http://localhost:3000/api/gui/auth/login', {
    method: 'POST',
    headers: { 'content-type': 'application/json', 'x-forwarded-for': ip },
    body: JSON.stringify({ password }),
  })
}

async function freshPost() {
  vi.resetModules()
  const mod = await import('@/app/api/gui/auth/login/route')
  return mod.POST
}

describe('login route', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    authMock.createSession.mockResolvedValue({ userId: 'u1', expiresAt: new Date() })
  })

  it('rejects a malformed body', async () => {
    const POST = await freshPost()
    const res = await POST(loginRequest(123))
    expect(res.status).toBe(400)
    expect(authMock.verifyPassword).not.toHaveBeenCalled()
  })

  it('rejects wrong credentials and audits the failure', async () => {
    authMock.verifyPassword.mockResolvedValue(false)
    const POST = await freshPost()
    const res = await POST(loginRequest('wrong'))
    expect(res.status).toBe(401)
    expect(authMock.createSession).not.toHaveBeenCalled()
    expect(authMock.audit).toHaveBeenCalledWith('login_failed', 'auth')
  })

  it('rate limits after five failures from the same IP', async () => {
    authMock.verifyPassword.mockResolvedValue(false)
    const POST = await freshPost()
    for (let i = 0; i < 5; i += 1) {
      expect((await POST(loginRequest('wrong', '203.0.113.9'))).status).toBe(401)
    }
    const blocked = await POST(loginRequest('wrong', '203.0.113.9'))
    expect(blocked.status).toBe(429)
    expect(authMock.verifyPassword).toHaveBeenCalledTimes(5)
  })

  it('creates a session on valid credentials', async () => {
    authMock.verifyPassword.mockResolvedValue(true)
    const POST = await freshPost()
    const res = await POST(loginRequest('correct', '203.0.113.10'))
    expect(res.status).toBe(200)
    expect(authMock.createSession).toHaveBeenCalledWith('203.0.113.10')
    expect(authMock.audit).toHaveBeenCalledWith('login_success', 'auth', 'u1', undefined, 'u1')
  })
})
