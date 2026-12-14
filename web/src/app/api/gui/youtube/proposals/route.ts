import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import { requireAdmin } from '@/lib/auth'
import { internalGet } from '@/lib/internal-api'

// Filtri e paginazione supportati dal backend per le proposte YouTube.
const FILTERS = ['q', 'cursor', 'limit']

export async function GET(req: NextRequest) {
  const s = await requireAdmin(); if (!s) return err('unauthorized', 401)
  const kind = req.nextUrl.searchParams.get('type') || 'audit'
  const sp = req.nextUrl.searchParams; const qs = new URLSearchParams()
  for (const k of FILTERS) { const v = sp.get(k); if (v) qs.set(k, v) }
  const suffix = qs.toString()
  const r = await internalGet(`/api/internal/youtube/proposals/${encodeURIComponent(kind)}${suffix ? `?${suffix}` : ''}`)
  if (!r.ok) return err(r.error || 'upstream_error', 502)
  return ok(r.data)
}
