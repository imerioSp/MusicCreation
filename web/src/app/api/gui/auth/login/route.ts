import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import {
  audit,
  clearLoginFailures,
  createSession,
  isLoginRateLimited,
  recordLoginFailure,
  verifyPassword,
} from '@/lib/auth'
import { loginSchema } from '@/lib/validators'
import { clientIp } from '@/lib/client-ip'

export async function POST(req: NextRequest) {
  const ip = clientIp(req)
  if (await isLoginRateLimited(ip)) {
    await audit('login_rate_limited', 'auth', undefined, { ip_present: ip !== 'unknown' })
    return err('too_many_requests', 429)
  }

  const body = await req.json().catch(() => null)
  const parsed = loginSchema.safeParse(body)
  if (!parsed.success) return err('invalid_body', 400)

  const valid = await verifyPassword(parsed.data.password)
  if (!valid) {
    await recordLoginFailure(ip)
    await audit('login_failed', 'auth')
    return err('invalid_credentials', 401)
  }

  await clearLoginFailures(ip)
  const session = await createSession(ip === 'unknown' ? undefined : ip)
  await audit('login_success', 'auth', session.userId, undefined, session.userId)
  return ok({ authenticated: true })
}
