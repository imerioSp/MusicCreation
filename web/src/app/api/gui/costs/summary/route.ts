import { err, ok } from '@/lib/api-response'
import { requireAdmin } from '@/lib/auth'
import { internalGet } from '@/lib/internal-api'
export async function GET() { const s = await requireAdmin(); if (!s) return err('unauthorized', 401); const r = await internalGet<any>('/api/internal/costs/subscriptions'); if (!r.ok) return err(r.error||'upstream_error',502); return ok((r.data as any)?.summary ?? r.data) }
