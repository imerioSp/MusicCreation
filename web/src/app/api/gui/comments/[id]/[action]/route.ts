import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import { audit, requireAdmin } from '@/lib/auth'
import { internalPost } from '@/lib/internal-api'
import { commentDraftSchema } from '@/lib/validators'

const ACTIONS = ['draft', 'approve', 'ignore', 'spam']

export async function POST(req: NextRequest, context: { params: Promise<{ id: string; action: string }> }) {
  const params = await context.params
  const s = await requireAdmin(); if (!s) return err('unauthorized', 401)
  const { id, action } = params
  if (!ACTIONS.includes(action)) return err('invalid_action', 400)
  let body: Record<string, unknown> = {}
  if (action === 'draft') {
    const parsed = commentDraftSchema.safeParse(await req.json().catch(() => ({})))
    if (!parsed.success) return err('invalid_body', 400)
    body = parsed.data
  }
  const r = await internalPost('/api/internal/comments/' + encodeURIComponent(id) + '/' + action, body)
  if (!r.ok) return err(r.error || 'upstream_error', 502)
  await audit('comment_' + action, 'comment_reply', id, action === 'draft' ? { length: String(body.reply_text || '').length } : undefined, s.userId)
  return ok(r.data)
}
