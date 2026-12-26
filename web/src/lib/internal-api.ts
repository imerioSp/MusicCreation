import 'server-only'

export type ApiResult<T = unknown> = { ok: boolean; data?: T; error?: string }
// Nessun URL predefinito: senza configurazione il segreto non deve partire verso nessuno.
const BASE = (process.env.BOT_API_BASE_URL || '').trim().replace(/\/+$/, '')
const SECRET = process.env.INTERNAL_API_SECRET || ''
// Le mutazioni sul bot possono richiedere fino a ~30s (3 tentativi GitHub da 10s
// ciascuno, più le attese tra un tentativo e l'altro): 8s interrompevano il lavoro
// reale lasciando lato bot un'operazione già avviata.
export const INTERNAL_API_TIMEOUT_MS = Number(process.env.INTERNAL_API_TIMEOUT_MS || 45000)

function headers() {
  return { 'Content-Type': 'application/json', 'X-Internal-Secret': SECRET }
}

/** Non lasciare mai il segreto interno nei messaggi d'errore restituiti alla GUI. */
function redactSecret(text: string): string {
  if (!SECRET || !text) return text
  return text.split(SECRET).join('[redacted]')
}

function timeoutSignal(): AbortSignal | undefined {
  if (typeof AbortSignal !== 'undefined' && typeof AbortSignal.timeout === 'function') {
    return AbortSignal.timeout(INTERNAL_API_TIMEOUT_MS)
  }
  return undefined
}

async function runFetch<T>(url: string, init: RequestInit): Promise<ApiResult<T>> {
  if (!BASE) return { ok: false, error: 'config_error:BOT_API_BASE_URL' }
  if (!SECRET) {
    // Config mancante, non una sessione scaduta: il bot risponderebbe 401 e la GUI
    // mostrerebbe un messaggio fuorviante.
    return { ok: false, error: 'config_error:INTERNAL_API_SECRET' }
  }
  try {
    const signal = timeoutSignal()
    const res = await fetch(url, signal ? { ...init, signal } : init)
    const json = await res.json().catch(() => ({ ok: false, error: 'invalid_json' }))
    if (!res.ok) return { ok: false, error: redactSecret((json as any)?.error || `http_${res.status}`) }
    return json as ApiResult<T>
  } catch (e: any) {
    const isAbort = e?.name === 'TimeoutError' || e?.name === 'AbortError'
    return { ok: false, error: isAbort ? 'upstream_timeout' : 'upstream_unreachable' }
  }
}

export async function internalGet<T>(path: string): Promise<ApiResult<T>> {
  return runFetch<T>(`${BASE}${path}`, { headers: headers(), cache: 'no-store' })
}

export async function internalPost<T>(path: string, body?: unknown): Promise<ApiResult<T>> {
  return runFetch<T>(`${BASE}${path}`, {
    method: 'POST',
    headers: headers(),
    body: JSON.stringify(body ?? {}),
    cache: 'no-store',
  })
}
