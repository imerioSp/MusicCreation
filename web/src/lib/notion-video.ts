/**
 * Adapter Notion lato GUI (IME-9, task T4) in sola lettura.
 *
 * Legge il database «Metadati Video (YouTube/Drive)» e restituisce il modello
 * condiviso di video-model.ts. Nessun secret viene mai loggato o restituito.
 * Se Notion non è configurato o non risponde, la GUI degrada con un errore
 * leggibile invece di bloccare la dashboard.
 */
import {
  buildNotionFilter,
  mapNotionPage,
  summarizeVideos,
  type VideoFilters,
  type VideoList,
  type VideoRecord,
  type VideoStats,
} from './video-model'

export const NOTION_API_BASE = 'https://api.notion.com/v1'
export const NOTION_TIMEOUT_MS = Number(process.env.NOTION_TIMEOUT_MS || 10000)
/** Numero massimo di pagine lette per i contatori della dashboard. */
export const STATS_MAX_PAGES = 5

export class NotionError extends Error {
  code: string
  status: number
  constructor(code: string, message: string, status = 502) {
    super(message)
    this.name = 'NotionError'
    this.code = code
    this.status = status
  }
}

type NotionConfig = { token: string; databaseId: string; dataSourceId: string; version: string }

export function notionConfig(): NotionConfig {
  const dataSourceId = String(process.env.NOTION_DATA_SOURCE_ID || '').trim()
  return {
    token: String(process.env.NOTION_TOKEN || '').trim(),
    databaseId: String(process.env.NOTION_DATABASE_ID || '').trim(),
    dataSourceId,
    // Il DB condiviso via data source usa l'API 2025-09-03; il database id classico la 2022-06-28.
    version: dataSourceId ? '2025-09-03' : '2022-06-28',
  }
}

export function isNotionConfigured(): boolean {
  const cfg = notionConfig()
  return Boolean(cfg.token && (cfg.databaseId || cfg.dataSourceId))
}

function timeoutSignal(): AbortSignal | undefined {
  if (typeof AbortSignal !== 'undefined' && typeof AbortSignal.timeout === 'function') {
    return AbortSignal.timeout(NOTION_TIMEOUT_MS)
  }
  return undefined
}

async function notionFetch(path: string, init: RequestInit, cfg: NotionConfig): Promise<any> {
  const signal = timeoutSignal()
  let res: Response
  try {
    res = await fetch(`${NOTION_API_BASE}${path}`, {
      ...init,
      signal,
      cache: 'no-store',
      headers: {
        Authorization: `Bearer ${cfg.token}`,
        'Notion-Version': cfg.version,
        'Content-Type': 'application/json',
        ...(init.headers || {}),
      },
    })
  } catch (e: any) {
    const abort = e?.name === 'TimeoutError' || e?.name === 'AbortError'
    throw new NotionError(
      abort ? 'notion_timeout' : 'notion_unreachable',
      abort ? 'Notion non ha risposto in tempo.' : 'Notion non è raggiungibile.',
    )
  }
  const json = await res.json().catch(() => null)
  if (!res.ok) {
    if (res.status === 401 || res.status === 403) {
      throw new NotionError('notion_unauthorized', 'Token Notion non valido o senza accesso al database.')
    }
    if (res.status === 404) {
      throw new NotionError('notion_database_not_found', 'Database Notion non trovato.')
    }
    if (res.status === 429) {
      throw new NotionError('notion_rate_limited', 'Notion ha limitato le richieste: riprova tra poco.')
    }
    throw new NotionError('notion_error', `Notion ha risposto con stato ${res.status}.`)
  }
  return json
}

function queryPath(cfg: NotionConfig): string {
  return cfg.dataSourceId
    ? `/data_sources/${encodeURIComponent(cfg.dataSourceId)}/query`
    : `/databases/${encodeURIComponent(cfg.databaseId)}/query`
}

function requireConfig(): NotionConfig {
  const cfg = notionConfig()
  if (!cfg.token || (!cfg.databaseId && !cfg.dataSourceId)) {
    throw new NotionError('notion_not_configured', 'Notion non è configurato: mancano NOTION_TOKEN o NOTION_DATABASE_ID.', 503)
  }
  return cfg
}

function pageSize(value?: number): number {
  const n = Number(value)
  if (!Number.isFinite(n)) return 25
  return Math.min(Math.max(Math.trunc(n), 1), 100)
}

/** Elenco video con filtri e paginazione. */
export async function queryVideos(filters: VideoFilters = {}): Promise<VideoList> {
  const cfg = requireConfig()
  const body: Record<string, unknown> = {
    page_size: pageSize(filters.pageSize),
    sorts: [{ timestamp: 'last_edited_time', direction: 'descending' }],
  }
  if (filters.cursor) body.start_cursor = filters.cursor
  const filter = buildNotionFilter(filters)
  if (filter) body.filter = filter

  const json = await notionFetch(queryPath(cfg), { method: 'POST', body: JSON.stringify(body) }, cfg)
  return {
    items: (json?.results || []).map(mapNotionPage),
    nextCursor: json?.next_cursor || null,
    hasMore: Boolean(json?.has_more),
  }
}

/** Dettaglio di un video (pagina Notion). */
export async function getVideo(pageId: string): Promise<VideoRecord | null> {
  const cfg = requireConfig()
  const json = await notionFetch(`/pages/${encodeURIComponent(pageId)}`, { method: 'GET' }, cfg)
  if (!json?.id) return null
  return mapNotionPage(json)
}

/** Contatori per la dashboard: legge al massimo STATS_MAX_PAGES pagine da 100. */
export async function videoStats(): Promise<VideoStats> {
  const all: VideoRecord[] = []
  let cursor: string | null = null
  let pages = 0
  do {
    const result = await queryVideos({ pageSize: 100, cursor: cursor || undefined })
    all.push(...result.items)
    cursor = result.nextCursor
    pages += 1
  } while (cursor && pages < STATS_MAX_PAGES)
  return summarizeVideos(all, Boolean(cursor))
}
