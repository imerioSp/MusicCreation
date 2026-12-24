import { channelLabel } from './channels'
import type { ProposalKind } from './actions'
import { itemPreview, itemSource, itemTitle, itemWhen } from './preview'
import { statusInfo } from './status'

export type ProposalSource = 'social' | 'youtube' | 'mail' | 'music'
export type ProposalBucket = 'pending' | 'approved' | 'applied' | 'error' | 'ignored' | 'other'

export type NormalizedProposal = {
  /** Chiave unica tra sorgenti diverse. */
  key: string
  id: string
  source: ProposalSource
  kind: ProposalKind
  typeLabel: string
  title: string
  status: string
  bucket: ProposalBucket
  archived: boolean
  platform: string
  channel: string
  date: string
  sortAt: number
  preview: string
  ytType?: string
  raw: any
}

export const PROPOSAL_BUCKETS: { id: ProposalBucket; label: string }[] = [
  { id: 'pending', label: 'In attesa' },
  { id: 'approved', label: 'Approvate' },
  { id: 'applied', label: 'Pubblicate' },
  { id: 'error', label: 'Con errore' },
  { id: 'ignored', label: 'Ignorate' },
]

/** Stati terminali: nascosti di default nell'archivio. L'errore non è archivio. */
const ARCHIVED_STATES = new Set(['sent', 'ignored', 'discarded', 'rejected', 'spam', 'published'])

export function statusBucket(status?: string | null): ProposalBucket {
  const key = String(status || 'pending').trim().toLowerCase()
  if (key === 'pending') return 'pending'
  if (key === 'approved') return 'approved'
  if (key === 'error' || key === 'failed' || key.includes('partial') || key === 'applied_with_errors') return 'error'
  if (key === 'ignored' || key === 'discarded' || key === 'rejected' || key === 'spam') return 'ignored'
  if (key === 'sent' || key === 'published' || (key.startsWith('applied') && key !== 'applied_with_errors')) return 'applied'
  return 'other'
}

export function isArchived(status?: string | null): boolean {
  const key = String(status || '').trim().toLowerCase()
  if (ARCHIVED_STATES.has(key)) return true
  return key.startsWith('applied') && key !== 'applied_with_errors'
}

function sortAtOf(item: any): number {
  const raw = item?.date || item?.created_at || item?.updated_at || item?.detected_at || item?.timestamp
  if (!raw) return 0
  if (typeof raw === 'number') return raw * 1000
  const time = Date.parse(String(raw))
  return Number.isNaN(time) ? 0 : time
}

export function normalizeProposal(
  source: ProposalSource,
  raw: any,
  options: { typeLabel?: string; kind?: ProposalKind; ytType?: string } = {},
): NormalizedProposal {
  const status = String(raw?.status || 'pending').toLowerCase()
  const kind: ProposalKind = options.kind ?? (source === 'youtube' ? 'youtube' : source === 'social' ? 'social' : source === 'music' ? 'music' : 'mail')
  const platform = String(raw?.platform || raw?.eligible_platforms?.[0] || (source === 'youtube' ? 'youtube' : source === 'music' ? 'music' : 'mail'))
  return {
    key: `${source}:${options.typeLabel || ''}:${String(raw?.id || raw?.title)}`,
    id: String(raw?.id || raw?.title),
    source,
    kind,
    typeLabel: options.typeLabel || source,
    title: itemTitle(raw),
    status,
    bucket: statusBucket(status),
    archived: isArchived(status),
    platform,
    channel: itemSource(raw),
    date: itemWhen(raw),
    sortAt: sortAtOf(raw),
    preview: itemPreview(raw),
    ytType: options.ytType,
    raw,
  }
}

/** Normalizza il payload di una sorgente (mail: mails + unsubs). */
export function normalizeProposals(source: ProposalSource, payload: any, options: { typeLabel?: string; ytType?: string } = {}): NormalizedProposal[] {
  if (source === 'mail') {
    const mails = Array.isArray(payload?.mails) ? payload.mails : []
    const unsubs = Array.isArray(payload?.unsubs) ? payload.unsubs : []
    return [
      ...mails.map((raw: any) => normalizeProposal('mail', raw, { ...options, typeLabel: 'Mail', kind: 'mail' })),
      ...unsubs.map((raw: any) => normalizeProposal('mail', raw, { ...options, typeLabel: 'Unsubscribe', kind: 'unsub' })),
    ]
  }
  const items = Array.isArray(payload?.items) ? payload.items : []
  return items.map((raw: any) => normalizeProposal(source, raw, options))
}

export type ProposalFilter = { buckets?: ProposalBucket[]; query?: string; archiveOnly?: boolean }

/**
 * Filtra le proposte: l'archivio è nascosto di default; con `archiveOnly`
 * si vedono solo gli stati terminali. Gli errori restano sempre visibili.
 */
export function filterProposals(items: NormalizedProposal[], filter: ProposalFilter = {}): NormalizedProposal[] {
  const needle = String(filter.query || '').trim().toLowerCase()
  const buckets = filter.buckets || []
  return items.filter((item) => {
    if (filter.archiveOnly ? !item.archived : item.archived) return false
    if (buckets.length > 0 && !buckets.includes(item.bucket)) return false
    return matchesQuery(item, needle)
  })
}

function matchesQuery(item: NormalizedProposal, needle: string): boolean {
  if (!needle) return true
  return [item.title, item.preview, item.platform, item.channel, channelLabel(item.channel), item.typeLabel, statusInfo(item.status).label]
    .join(' ')
    .toLowerCase()
    .includes(needle)
}

export function sortProposals(items: NormalizedProposal[]): NormalizedProposal[] {
  return [...items].sort((a, b) => b.sortAt - a.sortAt)
}

/**
 * Unisce la prima pagina fresca alla lista già caricata in un refresh
 * silenzioso: aggiorna gli elementi esistenti, aggiunge i nuovi e scarta
 * quelli spariti dal backend (archiviati o eliminati). Con `extraKeys` le
 * pagine aperte con «Carica altri» restano visibili.
 */
export function mergeProposalPage(
  previous: NormalizedProposal[],
  incoming: NormalizedProposal[],
  extraKeys: ReadonlySet<string> = new Set(),
): NormalizedProposal[] {
  const fresh = new Map(incoming.map((item) => [item.key, item]))
  const previousKeys = new Set(previous.map((item) => item.key))
  const merged = previous
    .filter((item) => fresh.has(item.key) || extraKeys.has(item.key))
    .map((item) => fresh.get(item.key) ?? item)
  for (const item of incoming) if (!previousKeys.has(item.key)) merged.push(item)
  return merged
}

/**
 * Unisce una nuova pagina alla precedente senza duplicati: il cursor a offset
 * può ripetere un elemento se durante lo scorrimento ne arriva uno in testa.
 * In caso di chiave ripetuta vince la versione più recente.
 */
export function mergeProposals(previous: NormalizedProposal[], incoming: NormalizedProposal[]): NormalizedProposal[] {
  const byKey = new Map<string, NormalizedProposal>()
  for (const item of previous) byKey.set(item.key, item)
  for (const item of incoming) byKey.set(item.key, item)
  return [...byKey.values()]
}

/**
 * Conteggi dei chip sullo stesso insieme che la lista può mostrare:
 * archivio incluso o escluso e testo cercato. Il filtro per gruppo non si applica,
 * così ogni chip mostra quante proposte troverebbe se lo attivassi.
 */
export function proposalBucketCounts(
  items: NormalizedProposal[],
  options: { archiveOnly?: boolean; query?: string } = {},
): Record<string, number> {
  const needle = String(options.query || '').trim().toLowerCase()
  const map: Record<string, number> = {}
  for (const bucket of PROPOSAL_BUCKETS) map[bucket.id] = 0
  for (const item of items) {
    if (options.archiveOnly ? !item.archived : item.archived) continue
    if (!matchesQuery(item, needle)) continue
    if (map[item.bucket] !== undefined) map[item.bucket] += 1
  }
  return map
}

const AUDIT_LABELS: Record<string, string> = {
  apply: 'Approvata',
  approve: 'Approvata',
  ignore: 'Ignorata',
  discard: 'Ignorata',
  reapprove: 'Rimandata in approvazione',
  retry: 'Nuovo tentativo di pubblicazione',
  reject: 'Ignorata',
  rate: 'Voto salvato',
}

export type ProposalAuditEvent = {
  id: string
  title: string
  detail?: string
  actor?: string
  date?: string
  tone?: 'neutral' | 'ok' | 'warn' | 'error' | 'info'
}

/** Converte `audit_log` del backend in eventi leggibili per la Timeline. */
export function proposalAuditEvents(raw: any): ProposalAuditEvent[] {
  const log = Array.isArray(raw?.audit_log) ? raw.audit_log : []
  return log.map((event: any, index: number) => {
    const action = String(event?.action || 'evento')
    const from = String(event?.from || '')
    const to = String(event?.to || '')
    const platforms = Array.isArray(event?.platforms) && event.platforms.length ? `piattaforme: ${event.platforms.join(', ')}` : ''
    return {
      id: String(event?.request_id || `${action}-${index}`),
      title: AUDIT_LABELS[action] || action.replace(/_/g, ' '),
      detail: [from || to ? `${from || '?'} → ${to || '?'}` : '', platforms, event?.detail].filter(Boolean).join(' · '),
      date: String(event?.at || ''),
      tone: action.includes('fail') || action === 'reject' ? 'error' : ['apply', 'approve'].includes(action) ? 'ok' : action === 'reapprove' ? 'warn' : 'neutral',
    }
  })
}
