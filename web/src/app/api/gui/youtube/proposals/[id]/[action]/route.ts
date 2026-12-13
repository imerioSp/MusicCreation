import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import { audit, requireAdmin } from '@/lib/auth'
import { internalPost } from '@/lib/internal-api'
import { reapproveNoteSchema } from '@/lib/validators'
export async function POST(req: NextRequest, context: { params: Promise<{ id: string; action: string }> }) {
  const params = await context.params;
  const s = await requireAdmin(); if (!s) return err('unauthorized', 401)
  const { id, action } = params; if (!['apply','ignore','reapprove','retry'].includes(action)) return err('invalid_action', 400)
  const kind = req.nextUrl.searchParams.get('type') || 'audit'
  let body: Record<string, unknown> = {}
  if (action === 'retry') body = await req.json().catch(() => ({}))
  if (action === 'reapprove') {
    const parsed = reapproveNoteSchema.safeParse(await req.json().catch(() => ({})))
    if (!parsed.success) return err('invalid_body', 400)
    body = parsed.data
  }
  const r = await internalPost('/api/internal/youtube/proposals/' + encodeURIComponent(kind) + '/' + encodeURIComponent(id) + '/' + action, body)
  if (!r.ok) return err(r.error || 'upstream_error', 502)
  await audit('youtube_' + kind + '_' + action, 'youtube_proposal', id, { kind, platforms: action === 'retry' ? (body as any)?.platforms : undefined, noteLength: action === 'reapprove' ? String(body.note || '').length : undefined }, s.userId)
  return ok(r.data)
}
