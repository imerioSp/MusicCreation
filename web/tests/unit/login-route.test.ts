import { beforeEach, describe, expect, it, vi } from 'vitest'
import { NextRequest } from 'next/server'

const { authMock, failures } = vi.hoisted(() => ({
  authMock: {
    verifyPassword: vi.fn(),
    createSession: vi.fn(),
    audit: vi.fn(),
    isLoginRateLimited: vi.fn(),
    recordLoginFailure: vi.fn(),
    clearLoginFailures: vi.fn(),
  },
  failures: { byIp: new Map<string, number>() },
}))
vi.mock('@/lib/auth', () => authMock)

function loginRequest(password: unknown, headers: Record<string, string> = { 'x-real-ip': '198.51.100.1' }) {
  return new NextRequest('http://localhost:3000/api/gui/auth/login', {
    method: 'POST',
    headers: { 'content-type': 'application/json', ...headers },
    body: JSON.stringify({ password }),
  })
}

async function freshRoute() {
  vi.resetModules()
  return import('@/app/api/gui/auth/login/route')
}

describe('login route', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    failures.byIp.clear()
    authMock.createSession.mockResolvedValue({ userId: 'u1', expiresAt: new Date() })
    // Store condiviso simulato: stesso conteggio per tutte le "istanze".
    authMock.isLoginRateLimited.mockImplementation(async (ip: string) => (failures.byIp.get(ip) || 0) >= 5)
    authMock.recordLoginFailure.mockImplementation(async (ip: string) => {
      failures.byIp.set(ip, (failures.byIp.get(ip) || 0) + 1)
    })
    authMock.clearLoginFailures.mockImplementation(async (ip: string) => {
      failures.byIp.delete(ip)
    })
  })

  it('rejects a malformed body', async () => {
    const { POST } = await freshRoute()
    const res = await POST(loginRequest(123))
    expect(res.status).toBe(400)
    expect(authMock.verifyPassword).not.toHaveBeenCalled()
  })

  it('rejects wrong credentials and records the failure', async () => {
    authMock.verifyPassword.mockResolvedValue(false)
    const { POST } = await freshRoute()
    const res = await POST(loginRequest('wrong'))
    expect(res.status).toBe(401)
    expect(authMock.createSession).not.toHaveBeenCalled()
    expect(authMock.recordLoginFailure).toHaveBeenCalledWith('198.51.100.1')
    expect(authMock.audit).toHaveBeenCalledWith('login_failed', 'auth')
  })

  it('rate limits after five failures from the same IP', async () => {
    authMock.verifyPassword.mockResolvedValue(false)
    const { POST } = await freshRoute()
    for (let i = 0; i < 5; i += 1) {
      expect((await POST(loginRequest('wrong', { 'x-real-ip': '203.0.113.9' }))).status).toBe(401)
    }
    const blocked = await POST(loginRequest('wrong', { 'x-real-ip': '203.0.113.9' }))
    expect(blocked.status).toBe(429)
    expect(authMock.verifyPassword).toHaveBeenCalledTimes(5)
  })

  it('uses the last x-forwarded-for hop, not the client-controlled first one', async () => {
    authMock.verifyPassword.mockResolvedValue(true)
    const { POST } = await freshRoute()
    const res = await POST(loginRequest('correct', { 'x-forwarded-for': '1.2.3.4, 203.0.113.10' }))
    expect(res.status).toBe(200)
    expect(authMock.createSession).toHaveBeenCalledWith('203.0.113.10')
  })

  it('prefers x-real-ip over x-forwarded-for', async () => {
    authMock.verifyPassword.mockResolvedValue(true)
    const { POST } = await freshRoute()
    await POST(loginRequest('correct', { 'x-real-ip': '203.0.113.11', 'x-forwarded-for': '1.2.3.4' }))
    expect(authMock.createSession).toHaveBeenCalledWith('203.0.113.11')
  })

  it('creates a session on valid credentials and clears failures', async () => {
    authMock.verifyPassword.mockResolvedValue(true)
    const { POST } = await freshRoute()
    const res = await POST(loginRequest('correct', { 'x-real-ip': '203.0.113.12' }))
    expect(res.status).toBe(200)
    expect(authMock.clearLoginFailures).toHaveBeenCalledWith('203.0.113.12')
    expect(authMock.createSession).toHaveBeenCalledWith('203.0.113.12')
    expect(authMock.audit).toHaveBeenCalledWith('login_success', 'auth', 'u1', undefined, 'u1')
  })
})
