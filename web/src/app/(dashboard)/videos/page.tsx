'use client'
import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'next/navigation'
import { Shell } from '@/components/Shell'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'
import { StatusBadge } from '@/components/StatusBadge'
import { CHANNELS, LANGUAGES, PUBLICATION_STATUSES, type VideoRecord } from '@/lib/video-model'
import { readSearchQuery } from '@/lib/global-search'
import { formatDate } from '@/lib/format'

type DetailState = { loading?: boolean; error?: string; data?: VideoRecord }

export default function VideosPage() {
  const searchParams = useSearchParams()
  const urlQuery = readSearchQuery(searchParams.toString())
  const [items, setItems] = useState<VideoRecord[]>([])
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [err, setErr] = useState('')
  const [notice, setNotice] = useState('')
  const [channel, setChannel] = useState('')
  const [status, setStatus] = useState('')
  const [language, setLanguage] = useState('')
  const [search, setSearch] = useState('')
  const [appliedSearch, setAppliedSearch] = useState('')
  const [openId, setOpenId] = useState<string | null>(null)
  const [details, setDetails] = useState<Record<string, DetailState>>({})

  const load = useCallback(async (cursor?: string) => {
    if (cursor) setLoadingMore(true)
    else setLoading(true)
    setErr('')
    const params = new URLSearchParams()
    if (channel) params.set('canale', channel)
    if (status) params.set('stato', status)
    if (language) params.set('lingua', language)
    if (appliedSearch) params.set('q', appliedSearch)
    if (cursor) params.set('cursor', cursor)

    const json = await fetch(`/api/gui/videos?${params.toString()}`)
      .then((r) => r.json())
      .catch((e) => ({ ok: false, error: String(e) }))

    if (json.ok) {
      const list: VideoRecord[] = json.data?.items || []
      setItems((prev) => (cursor ? [...prev, ...list] : list))
      setNextCursor(json.data?.nextCursor || null)
      setNotice(list.length === 0 && !cursor ? 'Nessun video trovato con questi filtri.' : '')
    } else {
      setErr(json.error || 'Errore')
      if (!cursor) setItems([])
    }
    setLoading(false)
    setLoadingMore(false)
  }, [channel, status, language, appliedSearch])

  useEffect(() => { void load() }, [load])

  // Ricerca globale della topbar: /videos?q=... riempie il filtro e resta allineata
  // anche quando la query cambia senza rimontare la pagina.
  useEffect(() => {
    setSearch(urlQuery)
    setAppliedSearch(urlQuery)
  }, [urlQuery])

  /** Carica il dettaglio senza toccare l'apertura: anche il retry resta nel pannello. */
  async function loadDetail(video: VideoRecord) {
    setDetails((d) => ({ ...d, [video.id]: { loading: true } }))
    const json = await fetch(`/api/gui/videos/${encodeURIComponent(video.id)}`)
      .then((r) => r.json())
      .catch((e) => ({ ok: false, error: String(e) }))
    setDetails((d) => ({ ...d, [video.id]: json.ok ? { data: json.data } : { error: json.error || 'Errore' } }))
  }

  async function toggleDetail(video: VideoRecord) {
    if (openId === video.id) { setOpenId(null); return }
    setOpenId(video.id)
    if (details[video.id]?.data || details[video.id]?.loading) return
    await loadDetail(video)
  }

  function resetFilters() {
    setChannel(''); setStatus(''); setLanguage(''); setSearch(''); setAppliedSearch('')
  }

  return (
    <Shell title="Video (metadati Notion)">
      {err === 'notion_not_configured' ? (
        <EmptyState title="Notion non configurato" description="Aggiungi NOTION_TOKEN e NOTION_DATABASE_ID nelle variabili d’ambiente del server per vedere i video." />
      ) : (
      <>
      <form
        className="card mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4"
        onSubmit={(e) => { e.preventDefault(); setAppliedSearch(search.trim()) }}
        aria-label="Filtri video"
      >
        <div>
          <label className="label" htmlFor="video-search">Cerca titolo</label>
          <input id="video-search" className="input" type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Titolo o nome record" />
        </div>
        <div>
          <label className="label" htmlFor="video-channel">Canale</label>
          <select id="video-channel" className="input" value={channel} onChange={(e) => setChannel(e.target.value)}>
            <option value="">Tutti</option>
            {CHANNELS.map((c) => <option key={c.slug} value={c.slug}>{c.label}</option>)}
          </select>
        </div>
        <div>
          <label className="label" htmlFor="video-status">Stato pubblicazione</label>
          <select id="video-status" className="input" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Tutti</option>
            {PUBLICATION_STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </div>
        <div>
          <label className="label" htmlFor="video-language">Lingua</label>
          <select id="video-language" className="input" value={language} onChange={(e) => setLanguage(e.target.value)}>
            <option value="">Tutte</option>
            {LANGUAGES.map((l) => <option key={l} value={l}>{l}</option>)}
          </select>
        </div>
        <div className="flex flex-wrap gap-2 sm:col-span-2 lg:col-span-4">
          <button type="submit" className="btn">Filtra</button>
          <button type="button" className="btn-secondary" onClick={resetFilters}>Azzera filtri</button>
        </div>
      </form>

      <div aria-live="polite" className="mb-3 text-sm text-mc-text-3">
        {loading ? 'Caricamento video…' : `${items.length} video caricati${nextCursor ? ' (altri disponibili)' : ''}`}
      </div>

      {err && <ErrorBanner error={err} onRetry={() => load()} />}
      {loading && <SkeletonList rows={4} />}
      {!loading && !err && items.length === 0 && <EmptyState>{notice || 'Nessun video trovato.'}</EmptyState>}

      <div className="space-y-3">
        {items.map((video) => {
          const open = openId === video.id
          const detail = details[video.id]
          const shown = detail?.data || video
          return (
            <article key={video.id} className="card">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0">
                  <h2 className="break-words font-medium">{video.youtubeTitle || video.name || 'Video senza titolo'}</h2>
                  <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-mc-text-3">
                    <span>{video.channelLabel}</span>
                    <span aria-hidden="true">·</span>
                    <span>{video.language || 'Lingua non indicata'}</span>
                    <span aria-hidden="true">·</span>
                    <span>Programmato: {formatDate(video.scheduledAt) || '—'}</span>
                    {video.publishedAt && (<><span aria-hidden="true">·</span><span>Pubblicato: {formatDate(video.publishedAt)}</span></>)}
                  </div>
                </div>
                <StatusBadge status={video.publicationStatus} />
              </div>

              <div className="mt-3 flex flex-wrap items-center gap-3 text-sm">
                <button
                  type="button"
                  className="btn-secondary"
                  aria-expanded={open}
                  aria-controls={`video-detail-${video.id}`}
                  onClick={() => void toggleDetail(video)}
                >
                  {open ? 'Chiudi dettaglio' : 'Apri dettaglio'}
                </button>
                {video.youtubeUrl && <a href={video.youtubeUrl} target="_blank" rel="noreferrer" className="link-touch">YouTube ↗</a>}
                {video.driveUrl && <a href={video.driveUrl} target="_blank" rel="noreferrer" className="link-touch">Drive ↗</a>}
              </div>

              {open && (
                <div id={`video-detail-${video.id}`} className="mt-3 border-t border-mc-border pt-3 text-sm">
                  {detail?.loading && <div className="text-mc-text-3">Caricamento dettaglio…</div>}
                  {detail?.error && <ErrorBanner error={detail.error} onRetry={() => void loadDetail(video)} />}
                  <dl className="grid gap-2 sm:grid-cols-2">
                    <div><dt className="text-xs text-mc-text-3">Record</dt><dd className="break-words">{shown.name || '—'}</dd></div>
                    <div><dt className="text-xs text-mc-text-3">Video ID</dt><dd className="break-words">{shown.videoId || '—'}</dd></div>
                    <div><dt className="text-xs text-mc-text-3">Canale</dt><dd>{shown.channelLabel}</dd></div>
                    <div><dt className="text-xs text-mc-text-3">Monetizzazione</dt><dd><StatusBadge status={shown.monetizationStatus || 'da verificare'} /></dd></div>
                    <div><dt className="text-xs text-mc-text-3">Data programmazione</dt><dd>{formatDate(shown.scheduledAt)}</dd></div>
                    <div><dt className="text-xs text-mc-text-3">Data pubblicazione</dt><dd>{formatDate(shown.publishedAt)}</dd></div>
                  </dl>
                  {shown.description && (
                    <div className="mt-3">
                      <div className="text-xs text-mc-text-3">Descrizione</div>
                      <p className="mt-1 whitespace-pre-wrap break-words text-mc-text">{shown.description}</p>
                    </div>
                  )}
                  {shown.tags?.length > 0 && (
                    <div className="mt-3">
                      <div className="text-xs text-mc-text-3">Tag</div>
                      <div className="mt-1 flex flex-wrap gap-2">
                        {shown.tags.map((tag) => <span key={tag} className="badge badge-neutral">{tag}</span>)}
                      </div>
                    </div>
                  )}
                  {shown.notes && (
                    <div className="mt-3">
                      <div className="text-xs text-mc-text-3">Note</div>
                      <p className="mt-1 whitespace-pre-wrap break-words text-mc-text">{shown.notes}</p>
                    </div>
                  )}
                </div>
              )}
            </article>
          )
        })}
      </div>

      {nextCursor && !loading && (
        <div className="mt-4">
          <button type="button" className="btn-secondary w-full" disabled={loadingMore} onClick={() => void load(nextCursor)}>
            {loadingMore ? 'Caricamento…' : 'Carica altri'}
          </button>
        </div>
      )}
      </>
      )}
    </Shell>
  )
}
