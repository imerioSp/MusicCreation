export type PlatformState = 'ok' | 'error' | 'pending'
export type PlatformOutcome = { platform: string; label: string; state: PlatformState; detail: string }

const LABELS: Record<string, string> = {
  youtube: 'YouTube',
  youtube_short: 'YouTube Short',
  tiktok: 'TikTok',
  instagram: 'Instagram',
  buffer: 'Buffer',
  mail: 'Mail',
  music: 'Musica',
  spotify: 'Spotify',
}

export function platformLabel(platform: string): string {
  return LABELS[platform] || platform.replace(/_/g, ' ')
}

function stateOf(raw: unknown): PlatformState {
  if (raw === null || raw === undefined || raw === '') return 'pending'
  const s = String(raw).toLowerCase()
  if (s.startsWith('ok') || s.includes('pubblicat') || s.includes('inviata')) return 'ok'
  if (s.includes('errore') || s.includes('error') || s.includes('fail')) return 'error'
  return 'pending'
}

/**
 * Esito per piattaforma di una proposta: usa `eligible_platforms` e `last_outcomes`
 * quando il backend li fornisce, altrimenti resta vuoto.
 */
export function platformOutcomes(item: any): PlatformOutcome[] {
  if (!item || typeof item !== 'object') return []
  const eligible: unknown[] = Array.isArray(item.eligible_platforms) ? item.eligible_platforms : []
  const rawOutcomes = item.last_outcomes && typeof item.last_outcomes === 'object' ? item.last_outcomes : {}
  const platforms = eligible.length > 0 ? eligible.map(String) : Object.keys(rawOutcomes)
  return platforms.map((platform) => {
    const raw = (rawOutcomes as Record<string, unknown>)[platform]
    return {
      platform,
      label: platformLabel(platform),
      state: stateOf(raw),
      detail: raw === undefined || raw === null ? '' : String(raw),
    }
  })
}

/** True se una piattaforma è ancora in invio (dispatch in corso). */
export function hasInProgressPlatform(item: any): boolean {
  if (!item || typeof item !== 'object') return false
  const attempts = item.platform_attempts
  if (attempts && typeof attempts === 'object' && Object.values(attempts).some((attempt: any) => String(attempt?.state || '') === 'dispatching')) {
    return true
  }
  const outcomes = item.last_outcomes
  return Boolean(outcomes && typeof outcomes === 'object' && Object.values(outcomes).some((raw) => String(raw ?? '').toLowerCase().includes('in corso')))
}

export type OutcomeSummary = { total: number; done: number; failed: number; partial: boolean; label: string; tone: 'ok' | 'error' | 'pending' | 'neutral' }

/** Riepilogo leggibile: "Parziale (2 di 3)", "Completata (3 di 3)", "Fallita (0 di 3)". */
export function outcomeSummary(outcomes: PlatformOutcome[]): OutcomeSummary {
  const total = outcomes.length
  const done = outcomes.filter((o) => o.state === 'ok').length
  const failed = outcomes.filter((o) => o.state === 'error').length
  const partial = total > 0 && done > 0 && done < total
  if (total === 0) return { total, done, failed, partial: false, label: '', tone: 'neutral' }
  if (done === total) return { total, done, failed, partial: false, label: `Completata (${done} di ${total})`, tone: 'ok' }
  if (failed === total) return { total, done, failed, partial: false, label: `Fallita (0 di ${total})`, tone: 'error' }
  if (partial) return { total, done, failed, partial, label: `Parziale (${done} di ${total})`, tone: 'pending' }
  if (failed > 0) return { total, done, failed, partial: false, label: `Errore (${done} di ${total})`, tone: 'error' }
  return { total, done, failed, partial: false, label: `In attesa (0 di ${total})`, tone: 'neutral' }
}

/** Piattaforme da reinviare: solo quelle in errore, mai quelle già riuscite. */
export function retryPlatforms(outcomes: PlatformOutcome[]): string[] {
  return outcomes.filter((o) => o.state === 'error').map((o) => o.platform)
}
