import { err, ok } from '@/lib/api-response'
import { audit, requireAdmin } from '@/lib/auth'
import { internalPost } from '@/lib/internal-api'
export async function POST() { const s = await requireAdmin(); if (!s) return err('unauthorized', 401); const r = await internalPost('/api/internal/youtube/audit/run', {}); if (!r.ok) return err(r.error||'upstream_error',502); await audit('youtube_audit_run','workflow',undefined,undefined,s.userId); return ok(r.data) }
