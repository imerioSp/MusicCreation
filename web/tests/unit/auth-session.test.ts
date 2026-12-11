import { beforeEach, describe, expect, it, vi } from 'vitest'
import crypto from 'crypto'
import bcrypt from 'bcryptjs'

const { cookieStore, prismaMock } = vi.hoisted(() => ({
  cookieStore: { get: vi.fn(), set: vi.fn(), delete: vi.fn() },
  prismaMock: {
    user: { findFirst: vi.fn(), create: vi.fn() },
    session: { create: vi.fn(), findUnique: vi.fn(), delete: vi.fn() },
    auditLog: { create: vi.fn() },
  },
}))

vi.mock('next/headers', () => ({ cookies: async () => cookieStore }))
vi.mock('@/lib/db', () => ({ prisma: prismaMock }))

import { createSession, destroySession, getSession, requireAdmin, verifyPassword } from '@/lib/auth'

const sha256 = (v: string) => crypto.createHash('sha256').update(v).digest('hex')

describe('web auth/session', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    cookieStore.get.mockReturnValue(undefined)
    prismaMock.session.delete.mockResolvedValue(undefined)
  })

  it('verifyPassword accepts the configured hash and rejects wrong input', async () => {
    process.env.GUI_ADMIN_PASSWORD_HASH = bcrypt.hashSync('correct horse', 4)
    expect(await verifyPassword('correct horse')).toBe(true)
    expect(await verifyPassword('wrong')).toBe(false)
    expect(await verifyPassword('')).toBe(false)
  })

  it('verifyPassword fails closed without a configured hash', async () => {
    delete process.env.GUI_ADMIN_PASSWORD_HASH
    expect(await verifyPassword('anything')).toBe(false)
  })

  it('createSession stores only the token hash and sets an httpOnly cookie', async () => {
    prismaMock.user.findFirst.mockResolvedValue(null)
    prismaMock.user.create.mockResolvedValue({ id: 'u1' })
    const res = await createSession('203.0.113.7')

    const data = prismaMock.session.create.mock.calls[0][0].data
    expect(data.userId).toBe('u1')
    expect(data.tokenHash).toMatch(/^[a-f0-9]{64}$/)
    expect(data.ipHash).toBe(sha256('203.0.113.7'))
    expect(res.userId).toBe('u1')

    const [name, token, opts] = cookieStore.set.mock.calls[0]
    expect(name).toBe('mc_gui_session')
    expect(sha256(token)).toBe(data.tokenHash)
    expect(opts.httpOnly).toBe(true)
    expect(opts.sameSite).toBe('strict')
  })

  it('getSession returns null without a cookie', async () => {
    expect(await getSession()).toBeNull()
    expect(prismaMock.session.findUnique).not.toHaveBeenCalled()
  })

  it('getSession looks up the hash, never the raw token', async () => {
    cookieStore.get.mockReturnValue({ value: 'raw-token' })
    prismaMock.session.findUnique.mockResolvedValue({ id: 's1', user: { role: 'ADMIN' } })
    const s = await getSession()
    expect(s?.id).toBe('s1')
    expect(prismaMock.session.findUnique.mock.calls[0][0].where.tokenHash).toBe(sha256('raw-token'))
  })

  it('getSession drops an expired session', async () => {
    cookieStore.get.mockReturnValue({ value: 'raw-token' })
    prismaMock.session.findUnique.mockResolvedValue({ id: 's1', expiresAt: new Date(Date.now() - 1000), user: {} })
    expect(await getSession()).toBeNull()
    expect(prismaMock.session.delete).toHaveBeenCalled()
    expect(cookieStore.delete).toHaveBeenCalledWith('mc_gui_session')
  })

  it('requireAdmin rejects a non-admin session', async () => {
    cookieStore.get.mockReturnValue({ value: 'raw-token' })
    prismaMock.session.findUnique.mockResolvedValue({ id: 's1', expiresAt: new Date(Date.now() + 10000), user: { role: 'USER' } })
    expect(await requireAdmin()).toBeNull()
  })

  it('requireAdmin accepts an admin session', async () => {
    cookieStore.get.mockReturnValue({ value: 'raw-token' })
    prismaMock.session.findUnique.mockResolvedValue({ id: 's1', expiresAt: new Date(Date.now() + 10000), user: { role: 'ADMIN' } })
    expect((await requireAdmin())?.id).toBe('s1')
  })

  it('destroySession deletes by hash and clears the cookie', async () => {
    cookieStore.get.mockReturnValue({ value: 'raw-token' })
    await destroySession()
    expect(prismaMock.session.delete).toHaveBeenCalledWith({ where: { tokenHash: sha256('raw-token') } })
    expect(cookieStore.delete).toHaveBeenCalledWith('mc_gui_session')
  })
})
