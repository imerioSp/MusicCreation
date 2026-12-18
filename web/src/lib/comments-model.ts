export type CommentTab = 'todo' | 'ready' | 'sent' | 'ignored' | 'spam'
export type CommentAction = 'draft' | 'approve' | 'ignore' | 'spam'

export const COMMENT_TABS: { id: CommentTab; label: string; statuses: string[] }[] = [
  { id: 'todo', label: 'Da gestire', statuses: ['pending', 'draft', 'error', 'failed'] },
  { id: 'ready', label: 'Pronti da inviare', statuses: ['approved'] },
  { id: 'sent', label: 'Inviati', statuses: ['sent'] },
  { id: 'ignored', label: 'Ignorati', statuses: ['discarded', 'ignored'] },
  { id: 'spam', label: 'Spam', statuses: ['spam'] },
]

export const REPLY_MAX = 1000

/**
 * Toni ammessi per la bozza di risposta. Gli id devono restare allineati a
 * _COMMENT_TONES in vercel_bot/api/internal_api.py.
 */
export const COMMENT_TONE_IDS = ['auto', 'amichevole', 'professionale', 'ironico', 'entusiasta'] as const
export type CommentTone = (typeof COMMENT_TONE_IDS)[number]
export const COMMENT_TONES: { id: CommentTone; label: string }[] = [
  { id: 'auto', label: 'Automatico' },
  { id: 'amichevole', label: 'Amichevole' },
  { id: 'professionale', label: 'Professionale' },
  { id: 'ironico', label: 'Ironico' },
  { id: 'entusiasta', label: 'Entusiasta' },
]

export const COMMENT_ACTION_LABELS: Record<CommentAction, string> = {
  draft: 'Salva bozza',
  approve: 'Approva e avvia invio',
  ignore: 'Ignora',
  spam: 'Segna spam',
}

export function statusesForTab(tab: CommentTab): string[] {
  return COMMENT_TABS.find((entry) => entry.id === tab)?.statuses ?? []
}

export type CommentsQueryInput = {
  tab: CommentTab
  platforms?: string[]
  channel?: string
  category?: string
  from?: string
  to?: string
  q?: string
  cursor?: string
  limit?: number
}

/** Costruisce la query string dei filtri della inbox (status dipende dalla tab). */
export function buildCommentsQuery(input: CommentsQueryInput): string {
  const params = new URLSearchParams()
  const statuses = statusesForTab(input.tab)
  if (statuses.length > 0) params.set('status', statuses.join(','))
  if (input.platforms?.length) params.set('platform', input.platforms.join(','))
  if (input.channel) params.set('channel', input.channel)
  if (input.category) params.set('category', input.category)
  if (input.from) params.set('from', input.from)
  if (input.to) params.set('to', input.to)
  if (input.q) params.set('q', input.q)
  if (input.cursor) params.set('cursor', input.cursor)
  if (input.limit) params.set('limit', String(input.limit))
  return params.toString()
}

const FALLBACK_CAN: Record<CommentAction, (status: string) => boolean> = {
  draft: (status) => !['approved', 'sent'].includes(status),
  approve: (status) => ['pending', 'draft', 'error', 'failed'].includes(status),
  ignore: (status) => !['discarded', 'spam', 'sent'].includes(status),
  spam: (status) => status !== 'spam',
}

/** Usa `can` del backend quando c'è, altrimenti le stesse regole del contratto. */
export function commentCan(item: any, action: CommentAction): boolean {
  const fromApi = item?.can?.[action]
  if (typeof fromApi === 'boolean') return fromApi
  return FALLBACK_CAN[action](String(item?.status || 'pending').toLowerCase())
}

export function replyLength(text: string): number {
  return Array.from(text || '').length
}

/** Etichetta leggibile del tono; un id ignoto ricade su «Automatico». */
export function toneLabel(id?: string | null): string {
  return COMMENT_TONES.find((entry) => entry.id === id)?.label ?? COMMENT_TONES[0].label
}

/**
 * Normalizza un tono ricevuto dall'esterno (dettaglio, API) sui valori canonici:
 * un id mancante o sconosciuto ricade su `auto`, così il radio non resta su un
 * valore che il backend non riconosce.
 */
export function normalizeCommentTone(value?: string | null): CommentTone {
  const id = String(value ?? '')
  return COMMENT_TONE_IDS.includes(id as CommentTone) ? (id as CommentTone) : 'auto'
}

/**
 * Messaggio del toast dopo il salvataggio bozza: mostra il tono restituito
 * dall'API e, se manca o non è riconosciuto, un'etichetta neutra (mai il tono
 * scelto in locale, che potrebbe non essere quello applicato).
 */
export function draftSavedToast(apiTone?: string | null): string {
  const label = COMMENT_TONES.find((entry) => entry.id === apiTone)?.label
  return label ? `Bozza salvata · tono ${label}.` : 'Bozza salvata · tono non indicato.'
}

/**
 * Body del salvataggio bozza: il tono è sempre uno di quelli ammessi dal backend,
 * `auto` quando manca o non è riconosciuto.
 */
export function commentDraftBody(replyText: string, tone?: string | null): { reply_text: string; tone: CommentTone } {
  return { reply_text: String(replyText || '').trim(), tone: normalizeCommentTone(tone) }
}

export function replyCounter(text: string, max = REPLY_MAX): { length: number; max: number; text: string; over: boolean } {
  const length = replyLength(text)
  return { length, max, text: `${length} / ${max} caratteri`, over: length > max }
}

/** URL esterno apribile in sicurezza: solo http/https, altrimenti null. */
export function safeExternalUrl(value: unknown): string | null {
  if (!value) return null
  try {
    const url = new URL(String(value))
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.toString() : null
  } catch {
    return null
  }
}

/**
 * Unisce la prima pagina appena riletta alla lista già mostrata, senza perdere
 * le pagine aperte con «Carica altri»: aggiorna gli elementi esistenti per id,
 * aggiunge i nuovi in coda e mantiene l'ordine per non far saltare la lista.
 */
export function mergeCommentPage<T extends { id: unknown }>(previous: T[], incoming: T[]): T[] {
  const fresh = new Map(incoming.map((item) => [String(item.id), item]))
  const seen = new Set<string>()
  const merged = previous.map((item) => {
    const key = String(item.id)
    seen.add(key)
    return fresh.get(key) ?? item
  })
  for (const item of incoming) {
    const key = String(item.id)
    if (seen.has(key)) continue
    seen.add(key)
    merged.push(item)
  }
  return merged
}

export type CommentAuditEvent = {
  id: string
  title: string
  detail?: string
  actor?: string
  date?: string
  tone?: 'neutral' | 'ok' | 'warn' | 'error' | 'info'
}

const AUDIT_LABELS: Record<string, string> = {
  draft: 'Bozza salvata',
  approve: 'Risposta approvata',
  approve_retry: 'Nuovo tentativo di invio',
  approve_failed: 'Invio non riuscito',
  ignore: 'Commento ignorato',
  spam: 'Segnato come spam',
}

export function commentAuditEvents(item: any): CommentAuditEvent[] {
  const log = Array.isArray(item?.audit_log) ? item.audit_log : []
  return log.map((event: any, index: number) => {
    const action = String(event?.action || 'evento')
    const from = String(event?.from || '')
    const to = String(event?.to || '')
    const transition = from || to ? `${from || '?'} → ${to || '?'}` : ''
    return {
      id: String(event?.request_id || `${action}-${index}`),
      title: AUDIT_LABELS[action] || action.replace(/_/g, ' '),
      detail: [transition, event?.detail].filter(Boolean).join(' · '),
      date: String(event?.at || ''),
      tone: action.includes('fail') ? 'error' : action === 'approve' ? 'ok' : 'neutral',
    }
  })
}
