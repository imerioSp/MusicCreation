import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import { audit, requireAdmin } from '@/lib/auth'
import { internalPost } from '@/lib/internal-api'
import { subStatusSchema } from '@/lib/validators'
export async function POST(req: NextRequest, context: { params: Promise<{ id: string }> }) {
  const params = await context.params;
  const s = await requireAdmin(); if (!s) return err('unauthorized', 401)
  const body = await req.json().catch(() => null); const parsed = subStatusSchema.safeParse(body); if (!parsed.success) return err('invalid_body', 400)
  const r = await internalPost('/api/internal/costs/subscriptions/' + encodeURIComponent(params.id) + '/status', parsed.data)
  if (!r.ok) return err(r.error || 'upstream_error', 502)
  await audit('subscription_status', 'subscription', params.id, { status: parsed.data.status }, s.userId)
  return ok(r.data)
}
