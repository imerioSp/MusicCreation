import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import { requireAdmin } from '@/lib/auth'
import { internalGet } from '@/lib/internal-api'
export async function GET(req: NextRequest) {
  const s = await requireAdmin(); if (!s) return err('unauthorized', 401)
  const kind = req.nextUrl.searchParams.get('type') || 'audit'
  const r = await internalGet('/api/internal/youtube/proposals/' + encodeURIComponent(kind))
  if (!r.ok) return err(r.error || 'upstream_error', 502)
  return ok(r.data)
}
