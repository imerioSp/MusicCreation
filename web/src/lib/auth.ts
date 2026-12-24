import crypto from 'crypto'
import bcrypt from 'bcryptjs'
import { cookies } from 'next/headers'
import { prisma } from './db'

const COOKIE = 'mc_gui_session'
const SESSION_TTL_HOURS = 12
function hashToken(token: string) { return crypto.createHash('sha256').update(token).digest('hex') }

export async function verifyPassword(password: string): Promise<boolean> {
  const hash = process.env.GUI_ADMIN_PASSWORD_HASH || ''
  if (!hash || !password) return false
  try { return await bcrypt.compare(password, hash) } catch { return false }
}

export async function createSession(ip?: string) {
  const token = crypto.randomBytes(32).toString('base64url')
  const tokenHash = hashToken(token)
  const expiresAt = new Date(Date.now() + SESSION_TTL_HOURS * 3600 * 1000)
  let user = await prisma.user.findFirst({ where: { role: 'ADMIN' } })
  if (!user) user = await prisma.user.create({ data: { role: 'ADMIN', displayName: 'Admin' } })
  await prisma.session.create({ data: { userId: user.id, tokenHash, expiresAt, ipHash: ip ? hashToken(ip) : null } })
  const jar = await cookies()
  jar.set(COOKIE, token, { httpOnly: true, secure: process.env.NODE_ENV === 'production', sameSite: 'strict', path: '/', expires: expiresAt })
  return { userId: user.id, expiresAt }
}

export async function getSession() {
  const jar = await cookies()
  const token = jar.get(COOKIE)?.value
  if (!token) return null
  const tokenHash = hashToken(token)
  const session = await prisma.session.findUnique({ where: { tokenHash }, include: { user: true } })
  if (!session) return null
  if (session.expiresAt < new Date()) { await prisma.session.delete({ where: { tokenHash } }).catch(() => {}); jar.delete(COOKIE); return null }
  return session
}

export async function requireAdmin() {
  const session = await getSession()
  if (!session?.user || session.user.role !== 'ADMIN') return null
  return session
}

const LOGIN_WINDOW_MS = 15 * 60 * 1000
const LOGIN_MAX_ATTEMPTS = 5

/** Chiave pseudonima per IP: il rate limit vive su AuditLog, condiviso tra istanze. */
function loginIpKey(ip: string): string {
  return `login_ip:${hashToken(ip)}`
}

export async function isLoginRateLimited(ip: string): Promise<boolean> {
  const count = await prisma.auditLog.count({
    where: {
      action: 'login_failed',
      entityId: loginIpKey(ip),
      createdAt: { gte: new Date(Date.now() - LOGIN_WINDOW_MS) },
    },
  })
  return count >= LOGIN_MAX_ATTEMPTS
}

export async function recordLoginFailure(ip: string): Promise<void> {
  await prisma.auditLog.create({
    data: { action: 'login_failed', entityType: 'auth', entityId: loginIpKey(ip) },
  })
}

export async function clearLoginFailures(ip: string): Promise<void> {
  await prisma.auditLog.deleteMany({
    where: { action: 'login_failed', entityId: loginIpKey(ip) },
  })
}

export async function destroySession() {
  const jar = await cookies()
  const token = jar.get(COOKIE)?.value
  if (token) { await prisma.session.delete({ where: { tokenHash: hashToken(token) } }).catch(() => {}) }
  jar.delete(COOKIE)
}

export async function audit(action: string, entityType: string, entityId?: string, metaJson?: Record<string, unknown>, actorUserId?: string) {
  try { await prisma.auditLog.create({ data: { action, entityType, entityId, metaJson: metaJson as any, actorUserId } }) } catch { /* never break request */ }
}
