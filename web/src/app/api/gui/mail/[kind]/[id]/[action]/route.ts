import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import { audit, requireAdmin } from '@/lib/auth'
import { internalPost } from '@/lib/internal-api'
export async function POST(_req: NextRequest, context: { params: Promise<{ kind: string; id: string; action: string }> }) {
  const params = await context.params;
  const s = await requireAdmin(); if (!s) return err('unauthorized', 401)
  const { kind, id, action } = params; if (!['mail','unsub'].includes(kind) || !['approve','discard'].includes(action)) return err('invalid_params', 400)
  const r = await internalPost('/api/internal/mail/' + encodeURIComponent(kind) + '/' + encodeURIComponent(id) + '/' + encodeURIComponent(action), {})
  if (!r.ok) return err(r.error || 'upstream_error', 502)
  await audit('mail_' + kind + '_' + action, kind, id, undefined, s.userId)
  return ok(r.data)
}
