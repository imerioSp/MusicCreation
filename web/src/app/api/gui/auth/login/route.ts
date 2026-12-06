import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import { audit, createSession, verifyPassword } from '@/lib/auth'
import { loginSchema } from '@/lib/validators'
export async function POST(req: NextRequest) {
  const body = await req.json().catch(() => null)
  const parsed = loginSchema.safeParse(body)
  if (!parsed.success) return err('invalid_body', 400)
  const valid = await verifyPassword(parsed.data.password)
  if (!valid) { await audit('login_failed', 'auth'); return err('invalid_credentials', 401) }
  const ip = req.headers.get('x-forwarded-for')?.split(',')[0]?.trim()
  const session = await createSession(ip)
  await audit('login_success', 'auth', session.userId, undefined, session.userId)
  return ok({ authenticated: true })
}
