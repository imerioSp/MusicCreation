/**
 * Modello condiviso dei metadati video (IME-9, task T4/T6).
 *
 * Contratto unico con l'adapter Python degli script e degli agenti (task T2):
 * stessi nomi di campo, stessi slug di canale, stesse etichette di stato.
 * Questo file è puro (niente rete, niente segreti) così può essere usato
 * anche dalla GUI lato client.
 */

export type VideoRecord = {
  /** id della pagina Notion */
  id: string
  /** chiave stabile del record (proprietà Name) */
  name: string
  /** id tecnico del video (proprietà Video ID, schema v2) */
  videoId: string
  youtubeTitle: string
  description: string
  tags: string[]
  publishedAt: string | null
  scheduledAt: string | null
  youtubeUrl: string | null
  driveUrl: string | null
  /** slug del canale: spim, itphonk */
  channel: string
  /** nome mostrato in Notion: "spim ai project", "ItPhonk" */
  channelLabel: string
  language: string
  monetizationStatus: string
  publicationStatus: string
  notes: string
  lastEditedAt: string | null
}

export type VideoFilters = {
  channel?: string
  language?: string
  status?: string
  query?: string
  cursor?: string
  pageSize?: number
}

export type VideoList = {
  items: VideoRecord[]
  nextCursor: string | null
  hasMore: boolean
}

export type VideoStats = {
  total: number
  truncated: boolean
  byChannel: Record<string, number>
  byPublicationStatus: Record<string, number>
  updatedAt: string
}

/** Mappatura esplicita canale Notion (nome visualizzato) ↔ slug del repo. */
export const CHANNELS = [
  { slug: 'spim', label: 'spim ai project' },
  { slug: 'itphonk', label: 'ItPhonk' },
] as const

export const LANGUAGES = ['IT', 'EN', 'DE', 'MULTI'] as const

/** Valori dello status "Stato Pubblicazione" (schema v2). */
export const PUBLICATION_STATUSES = [
  'Bozza',
  'Proposto',
  'Approvato',
  'Programmato',
  'Pubblicato',
  'Fallito',
] as const

/** Nomi che lo script Python usa per i gruppi dello status. */
export const PUBLICATION_GROUPS: Record<string, 'todo' | 'in_progress' | 'complete'> = {
  Bozza: 'todo',
  Proposto: 'todo',
  Approvato: 'in_progress',
  Programmato: 'in_progress',
  Pubblicato: 'complete',
  Fallito: 'complete',
}

export function channelLabel(slug?: string | null): string {
  const value = String(slug || '').trim().toLowerCase()
  const hit = CHANNELS.find((c) => c.slug === value || c.label.toLowerCase() === value)
  return hit ? hit.label : String(slug || '').trim()
}

export function channelSlug(name?: string | null): string {
  const value = String(name || '').trim().toLowerCase()
  const hit = CHANNELS.find((c) => c.slug === value || c.label.toLowerCase() === value)
  if (hit) return hit.slug
  return value.replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'sconosciuto'
}

function plainText(prop: any): string {
  const arr = prop?.type === 'title' ? prop.title : prop?.type === 'rich_text' ? prop.rich_text : null
  return (arr || []).map((t: any) => t?.plain_text || '').join('').trim()
}

function selectName(prop: any): string {
  return String(prop?.select?.name || prop?.status?.name || '').trim()
}

function dateStart(prop: any): string | null {
  return prop?.date?.start || null
}

function urlValue(prop: any): string | null {
  return prop?.url || null
}

/** Converte una pagina Notion nel record condiviso. Tollerante ai campi mancanti. */
export function mapNotionPage(page: any): VideoRecord {
  const p = page?.properties || {}
  const label = selectName(p['Canale'])
  return {
    id: String(page?.id || ''),
    name: plainText(p['Name']) || plainText(p['Nome']) || '',
    videoId: plainText(p['Video ID']),
    youtubeTitle: plainText(p['Titolo YouTube']),
    description: plainText(p['Descrizione']),
    tags: plainText(p['Tag'])
      .split(',')
      .map((t) => t.trim())
      .filter(Boolean),
    publishedAt: dateStart(p['Data Pubblicazione']),
    scheduledAt: dateStart(p['Data Programmazione']),
    youtubeUrl: urlValue(p['Link YouTube']),
    driveUrl: urlValue(p['Link Drive']),
    channel: channelSlug(label),
    channelLabel: label || 'Canale non indicato',
    language: selectName(p['Lingua']).toUpperCase(),
    monetizationStatus: selectName(p['Stato Monetizzazione']),
    publicationStatus: selectName(p['Stato Pubblicazione']) || 'Bozza',
    notes: plainText(p['Note']),
    lastEditedAt: page?.last_edited_time || null,
  }
}

/** Filtro Notion equivalente ai filtri della GUI. */
export function buildNotionFilter(filters: VideoFilters = {}): any | undefined {
  const and: any[] = []
  if (filters.channel) and.push({ property: 'Canale', select: { equals: channelLabel(filters.channel) } })
  if (filters.language) and.push({ property: 'Lingua', select: { equals: filters.language.toUpperCase() } })
  if (filters.status) and.push({ property: 'Stato Pubblicazione', status: { equals: filters.status } })
  const q = String(filters.query || '').trim()
  if (q) {
    and.push({
      or: [
        { property: 'Name', title: { contains: q } },
        { property: 'Titolo YouTube', rich_text: { contains: q } },
      ],
    })
  }
  if (and.length === 0) return undefined
  return and.length === 1 ? and[0] : { and }
}

/**
 * Difesa sul confine API (IME-174): la dashboard non deve crashare se la
 * risposta è ok ma manca `byChannel`, `byPublicationStatus` o un altro campo
 * (per esempio con una GUI nuova su un backend vecchio). I campi assenti o di
 * tipo errato diventano valori vuoti sicuri, quelli validi restano.
 */
export function normalizeVideoStats(input: unknown): VideoStats {
  const raw = input && typeof input === 'object' && !Array.isArray(input) ? (input as Record<string, unknown>) : {}
  const counts = (value: unknown): Record<string, number> => {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
    const out: Record<string, number> = {}
    for (const [key, count] of Object.entries(value as Record<string, unknown>)) {
      if (typeof count === 'number' && Number.isFinite(count)) out[key] = count
    }
    return out
  }
  return {
    total: typeof raw.total === 'number' && Number.isFinite(raw.total) ? raw.total : 0,
    truncated: raw.truncated === true,
    byChannel: counts(raw.byChannel),
    byPublicationStatus: counts(raw.byPublicationStatus),
    updatedAt: typeof raw.updatedAt === 'string' ? raw.updatedAt : '',
  }
}

/** Contatori per la dashboard (task T6). */
export function summarizeVideos(items: VideoRecord[], truncated = false): VideoStats {
  const byChannel: Record<string, number> = {}
  const byPublicationStatus: Record<string, number> = {}
  for (const item of items) {
    const channel = item.channel || 'sconosciuto'
    byChannel[channel] = (byChannel[channel] || 0) + 1
    const status = item.publicationStatus || 'Bozza'
    byPublicationStatus[status] = (byPublicationStatus[status] || 0) + 1
  }
  return { total: items.length, truncated, byChannel, byPublicationStatus, updatedAt: new Date().toISOString() }
}
