/** Campi comuni delle proposte e delle mail, con fallback sicuri. */
export function itemTitle(item: any): string {
  return String(item?.subject || item?.title || item?.service || item?.sender_name || item?.name || item?.id || 'Elemento senza titolo')
}

export function itemSource(item: any): string {
  return String(item?.from || item?.account || item?.channel || item?.artist || item?.source || '')
}

export function itemWhen(item: any): string {
  const raw = item?.date || item?.created_at || item?.updated_at || item?.detected_at || item?.timestamp || ''
  if (!raw) return ''
  if (typeof raw === 'number') return new Date(raw * 1000).toLocaleString('it-IT')
  const d = new Date(raw)
  return Number.isNaN(d.getTime()) ? String(raw) : d.toLocaleString('it-IT')
}

/** Testo da mostrare in anteprima prima di approvare: corpo mail, caption o descrizione proposta. */
export function itemPreview(item: any): string {
  const candidates = [
    item?.body,
    item?.reply_text,
    item?.original_comment,
    item?.proposed?.new_caption,
    item?.proposed?.new_description,
    item?.proposed?.new_title,
    item?.copies?.instagram,
    item?.copies?.tiktok,
    item?.copies?.yt_description,
    item?.current?.description,
    item?.current?.title,
    item?.summary,
  ]
  const text = candidates.find((c) => typeof c === 'string' && c.trim().length > 0)
  return text ? String(text) : ''
}
