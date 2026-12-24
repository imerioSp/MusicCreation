/**
 * Canali configurabili, coerenti con i profili Python (`channels.py`): due slot
 * fissi (`channel_a`, `channel_b`) con nome e alias presi da
 * `NEXT_PUBLIC_CHANNELS` o `CHANNELS_CONFIG`. Senza configurazione valgono nomi
 * neutri. Sul client arriva solo `NEXT_PUBLIC_CHANNELS`, ripulito e incorporato
 * in build da `next.config.mjs`.
 */
export const CHANNEL_SLOTS = ['channel_a', 'channel_b'] as const
export type ChannelSlot = (typeof CHANNEL_SLOTS)[number]
export type Channel = { slug: ChannelSlot; label: string; aliases: string[] }

const DEFAULT_LABELS: Record<ChannelSlot, string> = { channel_a: 'Channel A', channel_b: 'Channel B' }

export function parseChannels(raw?: string | null): Channel[] {
  const text = String(raw || '').trim()
  let data: Record<string, any> = {}
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      throw new Error('CHANNELS_CONFIG non valido: atteso un oggetto JSON.')
    }
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
      throw new Error('CHANNELS_CONFIG non valido: atteso un oggetto JSON.')
    }
  }
  return CHANNEL_SLOTS.map((slug) => ({
    slug,
    label: String(data[slug]?.name || '').trim() || DEFAULT_LABELS[slug],
    aliases: Array.isArray(data[slug]?.aliases) ? data[slug].aliases.map(String) : [],
  }))
}

export const CHANNELS: readonly Channel[] = parseChannels(process.env.NEXT_PUBLIC_CHANNELS || process.env.CHANNELS_CONFIG)

export function findChannel(value?: string | null): Channel | undefined {
  const key = String(value || '').trim().toLowerCase()
  if (!key) return undefined
  return CHANNELS.find((c) => [c.slug, c.label, ...c.aliases].some((term) => term.trim().toLowerCase() === key))
}

/** Nome da mostrare; un valore non riconosciuto resta com'è. */
export function channelLabel(value?: string | null): string {
  return findChannel(value)?.label ?? String(value || '').trim()
}

export function channelSlug(name?: string | null): string {
  const hit = findChannel(name)
  if (hit) return hit.slug
  const value = String(name || '').trim().toLowerCase()
  return value.replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'sconosciuto'
}
