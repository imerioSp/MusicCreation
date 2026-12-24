import { ok, err } from '@/lib/api-response'
import { requireAdmin } from '@/lib/auth'
export async function GET() { const s = await requireAdmin(); if (!s) return err('unauthorized', 401); return ok({ role: s.user.role, userIdMasked: s.userId.slice(0, 6) + '…' }) }
