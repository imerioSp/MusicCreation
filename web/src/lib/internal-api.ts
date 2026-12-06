export type ApiResult<T = unknown> = { ok: boolean; data?: T; error?: string }
const BASE = (process.env.BOT_API_BASE_URL || 'https://music-creation-psi.vercel.app').replace(/\/$/, '')
const SECRET = process.env.INTERNAL_API_SECRET || ''
function headers() { return { 'Content-Type': 'application/json', 'X-Internal-Secret': SECRET } }
export async function internalGet<T>(path: string): Promise<ApiResult<T>> {
  const res = await fetch(`${BASE}${path}`, { headers: headers(), cache: 'no-store' })
  const json = await res.json().catch(() => ({ ok: false, error: 'invalid_json' }))
  if (!res.ok) return { ok: false, error: (json as any)?.error || `http_${res.status}` }
  return json as ApiResult<T>
}
export async function internalPost<T>(path: string, body?: unknown): Promise<ApiResult<T>> {
  const res = await fetch(`${BASE}${path}`, { method: 'POST', headers: headers(), body: JSON.stringify(body ?? {}), cache: 'no-store' })
  const json = await res.json().catch(() => ({ ok: false, error: 'invalid_json' }))
  if (!res.ok) return { ok: false, error: (json as any)?.error || `http_${res.status}` }
  return json as ApiResult<T>
}
