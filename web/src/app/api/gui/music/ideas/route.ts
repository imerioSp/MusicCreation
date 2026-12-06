import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import { requireAdmin } from '@/lib/auth'
import { internalGet } from '@/lib/internal-api'
export async function GET(req: NextRequest) {
  const s = await requireAdmin(); if (!s) return err('unauthorized', 401)
  const sp = req.nextUrl.searchParams; const qs = new URLSearchParams()
  for (const k of ['status','q','limit','cursor']) { const v = sp.get(k); if (v) qs.set(k, v) }
  const r = await internalGet('/api/internal/music/ideas?' + qs.toString())
  if (!r.ok) return err(r.error || 'upstream_error', 502)
  return ok(r.data)
}
