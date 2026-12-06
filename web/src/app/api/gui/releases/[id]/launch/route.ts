import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import { audit, requireAdmin } from '@/lib/auth'
import { internalPost } from '@/lib/internal-api'
export async function POST(_req: NextRequest, { params }: { params: { id: string } }) {
  const s = await requireAdmin(); if (!s) return err('unauthorized', 401)
  const r = await internalPost('/api/internal/releases/' + encodeURIComponent(params.id) + '/launch', {})
  if (!r.ok) return err(r.error || 'upstream_error', 502)
  await audit('release_launch', 'release', params.id, undefined, s.userId)
  return ok(r.data)
}
