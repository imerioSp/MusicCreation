import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import { audit, requireAdmin } from '@/lib/auth'
import { internalPost } from '@/lib/internal-api'
export async function POST(req: NextRequest, context: { params: Promise<{ id: string; action: string }> }) {
  const params = await context.params;
  const s = await requireAdmin(); if (!s) return err('unauthorized', 401)
  const { id, action } = params; if (!['apply','ignore'].includes(action)) return err('invalid_action', 400)
  const kind = req.nextUrl.searchParams.get('type') || 'audit'
  const r = await internalPost('/api/internal/youtube/proposals/' + encodeURIComponent(kind) + '/' + encodeURIComponent(id) + '/' + action, {})
  if (!r.ok) return err(r.error || 'upstream_error', 502)
  await audit('youtube_' + kind + '_' + action, 'youtube_proposal', id, { kind }, s.userId)
  return ok(r.data)
}
