import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import { audit, requireAdmin } from '@/lib/auth'
import { internalPost } from '@/lib/internal-api'
import { ratingSchema } from '@/lib/validators'
export async function POST(req: NextRequest, context: { params: Promise<{ id: string; action: string }> }) {
  const params = await context.params;
  const s = await requireAdmin(); if (!s) return err('unauthorized', 401)
  const { id, action } = params; if (!['approve','reject','rate'].includes(action)) return err('invalid_action', 400)
  const body = await req.json().catch(() => ({}))
  if (action === 'rate') {
    const parsed = ratingSchema.safeParse(body); if (!parsed.success) return err('invalid_body', 400)
    const r = await internalPost('/api/internal/music/ideas/' + encodeURIComponent(id) + '/rate', parsed.data)
    if (!r.ok) return err(r.error || 'upstream_error', 502)
    await audit('music_rate', 'idea', id, { rating: parsed.data.rating }, s.userId)
    return ok(r.data)
  }
  const r = await internalPost('/api/internal/music/ideas/' + encodeURIComponent(id) + '/' + action, {})
  if (!r.ok) return err(r.error || 'upstream_error', 502)
  await audit('music_' + action, 'idea', id, undefined, s.userId)
  return ok(r.data)
}
