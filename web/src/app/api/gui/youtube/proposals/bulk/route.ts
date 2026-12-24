import { NextRequest } from 'next/server'
import { err, ok } from '@/lib/api-response'
import { audit, requireAdmin } from '@/lib/auth'
import { internalPost } from '@/lib/internal-api'

/** Azioni bulk consentite: approva o scarta le proposte in attesa. */
const ACTIONS = ['apply', 'ignore'] as const
const KINDS = ['audit', 'schedule', 'playlist'] as const
/** Limite di id per singola richiesta dell'endpoint interno (`_BULK_MAX`). */
const BULK_MAX = 20

type BulkData = { ok?: boolean; applied?: number; ignored?: number; requested?: number; error?: string }

/** Errori di validazione dell'endpoint interno: colpa della richiesta, non del servizio. */
function upstreamStatus(error: string): 400 | 502 {
  const code = error.split(':')[0].trim()
  return ['missing_ids', 'unknown_action', 'unknown_kind', 'confirmation_required', 'too_many_ids'].includes(code) ? 400 : 502
}

export async function POST(req: NextRequest) {
  const s = await requireAdmin(); if (!s) return err('unauthorized', 401)
  const kind = req.nextUrl.searchParams.get('type') || 'audit'
  if (!KINDS.includes(kind as (typeof KINDS)[number])) return err('invalid_type', 400)
  let body: Record<string, unknown> = {}
  try { body = await req.json() } catch { body = {} }
  const { action, ids } = body as { action?: unknown; ids?: unknown }
  if (!ACTIONS.includes(action as (typeof ACTIONS)[number])) return err('invalid_action', 400)
  const idList = Array.isArray(ids) ? ids.filter((i): i is string => typeof i === 'string' && i.trim() !== '') : []
  if (idList.length === 0) return err('missing_ids', 400)

  // L'endpoint interno accetta al massimo BULK_MAX id per richiesta: si spezza
  // in blocchi sequenziali (la scrittura delle proposte non è concorrente) e si
  // sommano gli esiti, così «Approva tutte» non fallisce con più di 20 proposte.
  const path = `/api/internal/youtube/proposals/${encodeURIComponent(kind)}/bulk`
  let applied = 0
  let ignored = 0
  let failure: string | null = null
  for (let start = 0; start < idList.length; start += BULK_MAX) {
    const chunk = idList.slice(start, start + BULK_MAX)
    const r = await internalPost(path, { action, ids: chunk })
    if (!r.ok) { failure = r.error || 'upstream_error'; break }
    const data = (r.data || {}) as BulkData
    applied += data.applied ?? 0
    ignored += data.ignored ?? 0
  }

  await audit('youtube_' + kind + '_bulk_' + action, 'youtube_proposal_bulk', undefined, { kind, action, count: idList.length, applied, ignored }, s.userId)

  if (failure) {
    // Nulla è stato fatto: errore vero. A metà, si restituisce anche l'esito
    // parziale già ottenuto, così la dashboard dice quante proposte sono state
    // gestite davvero invece di mostrare solo un errore generico.
    if (applied + ignored === 0) return err(failure, upstreamStatus(failure))
    return ok({ ok: false, error: failure, applied, ignored, requested: idList.length })
  }
  return ok({ ok: true, applied, ignored, requested: idList.length })
}
