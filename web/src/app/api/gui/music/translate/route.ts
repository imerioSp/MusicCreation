import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import { audit, requireAdmin } from '@/lib/auth'
import { internalPost } from '@/lib/internal-api'
import { translateSchema } from '@/lib/validators'
export async function POST(req: NextRequest) {
  const s = await requireAdmin(); if (!s) return err('unauthorized', 401)
  const body = await req.json().catch(() => null); const parsed = translateSchema.safeParse(body); if (!parsed.success) return err('invalid_body', 400)
  const r = await internalPost('/api/internal/music/translate', parsed.data); if (!r.ok) return err(r.error||'upstream_error',502)
  await audit('music_translate','workflow',parsed.data.idea_id,{title:parsed.data.title},s.userId); return ok(r.data)
}
