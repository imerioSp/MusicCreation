export type ApiResult<T = unknown> = { ok: boolean; data?: T; error?: string }
const BASE = (process.env.BOT_API_BASE_URL || 'https://music-creation-psi.vercel.app').replace(/\/$/, '')
const SECRET = process.env.INTERNAL_API_SECRET || ''
const TIMEOUT_MS = Number(process.env.INTERNAL_API_TIMEOUT_MS || 8000)

function headers() {
  return { 'Content-Type': 'application/json', 'X-Internal-Secret': SECRET }
}

function timeoutSignal(): AbortSignal | undefined {
  if (typeof AbortSignal !== 'undefined' && typeof AbortSignal.timeout === 'function') {
    return AbortSignal.timeout(TIMEOUT_MS)
  }
  return undefined
}

async function runFetch<T>(url: string, init: RequestInit): Promise<ApiResult<T>> {
  try {
    const signal = timeoutSignal()
    const res = await fetch(url, signal ? { ...init, signal } : init)
    const json = await res.json().catch(() => ({ ok: false, error: 'invalid_json' }))
    if (!res.ok) return { ok: false, error: (json as any)?.error || `http_${res.status}` }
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
