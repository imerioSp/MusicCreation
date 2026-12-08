import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import { audit, createSession, verifyPassword } from '@/lib/auth'
import { loginSchema } from '@/lib/validators'

const WINDOW_MS = 15 * 60 * 1000
const MAX_ATTEMPTS = 5
const attemptsByIp = new Map<string, number[]>()

function isRateLimited(ipKey: string, now: number): boolean {
  const recent = (attemptsByIp.get(ipKey) || []).filter((ts) => now - ts < WINDOW_MS)
  if (recent.length === 0) {
    attemptsByIp.delete(ipKey)
    return false
  }
  attemptsByIp.set(ipKey, recent)
  return recent.length >= MAX_ATTEMPTS
}

function recordFailure(ipKey: string, now: number): void {
  const recent = (attemptsByIp.get(ipKey) || []).filter((ts) => now - ts < WINDOW_MS)
  recent.push(now)
  attemptsByIp.set(ipKey, recent)
}

export async function POST(req: NextRequest) {
  const ip = req.headers.get('x-forwarded-for')?.split(',')[0]?.trim() || 'unknown'
  const now = Date.now()
  if (isRateLimited(ip, now)) {
    await audit('login_rate_limited', 'auth', undefined, { ip_present: ip !== 'unknown' })
    return err('too_many_requests', 429)
  }

  const body = await req.json().catch(() => null)
  const parsed = loginSchema.safeParse(body)
  if (!parsed.success) return err('invalid_body', 400)

  const valid = await verifyPassword(parsed.data.password)
  if (!valid) {
    recordFailure(ip, now)
    await audit('login_failed', 'auth')
    return err('invalid_credentials', 401)
  }

  attemptsByIp.delete(ip)
  const session = await createSession(ip === 'unknown' ? undefined : ip)
  await audit('login_success', 'auth', session.userId, undefined, session.userId)
  return ok({ authenticated: true })
}
