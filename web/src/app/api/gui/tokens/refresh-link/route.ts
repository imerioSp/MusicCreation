import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import { audit, requireAdmin } from '@/lib/auth'
import { internalPost } from '@/lib/internal-api'
import { refreshLinkSchema } from '@/lib/validators'
export async function POST(req: NextRequest) {
  const s = await requireAdmin(); if (!s) return err('unauthorized', 401)
  const body = await req.json().catch(() => null); const parsed = refreshLinkSchema.safeParse(body); if (!parsed.success) return err('invalid_body', 400)
  const r = await internalPost('/api/internal/tokens/refresh-link', parsed.data); if (!r.ok) return err(r.error||'upstream_error',502)
  await audit('token_refresh_link','oauth',parsed.data.channel,{channel:parsed.data.channel},s.userId); return ok(r.data)
}
