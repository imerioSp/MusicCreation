import { err, ok } from '@/lib/api-response'
import { requireAdmin } from '@/lib/auth'
import { internalGet } from '@/lib/internal-api'

export async function GET(_req: Request, context: { params: Promise<{ id: string }> }) {
  const params = await context.params
  const s = await requireAdmin(); if (!s) return err('unauthorized', 401)
  const r = await internalGet('/api/internal/comments/' + encodeURIComponent(params.id))
  if (!r.ok) return err(r.error || 'upstream_error', 502)
  return ok(r.data)
}
