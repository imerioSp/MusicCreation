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

export type OutcomeSummary = { total: number; done: number; failed: number; partial: boolean; label: string }

/** Riepilogo tipo "Parziale (2 di 3)". */
export function outcomeSummary(outcomes: PlatformOutcome[]): OutcomeSummary {
  const total = outcomes.length
  const done = outcomes.filter((o) => o.state === 'ok').length
  const failed = outcomes.filter((o) => o.state === 'error').length
  const partial = total > 0 && done > 0 && done < total
  return { total, done, failed, partial, label: partial ? `Parziale (${done} di ${total})` : '' }
}
