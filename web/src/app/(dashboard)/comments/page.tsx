'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { useRouter, useSearchParams } from 'next/navigation'
import { Shell } from '@/components/Shell'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'
import { StatusBadge } from '@/components/StatusBadge'
import { Button } from '@/components/ui/Button'
import { CommentCard } from '@/components/ui/CommentCard'
import { ConfirmSheet } from '@/components/ui/ConfirmSheet'
import { Drawer } from '@/components/ui/Drawer'
import { FilterBar } from '@/components/ui/FilterBar'
import { PlatformBadge } from '@/components/ui/PlatformBadge'
import { ReplyEditor } from '@/components/ui/ReplyEditor'
import { Tabs } from '@/components/ui/Tabs'
import { Timeline } from '@/components/ui/Timeline'
import { ToastRegion, type ToastItem } from '@/components/ui/Toast'
import { ToneSelector } from '@/components/ui/ToneSelector'
import {
  COMMENT_TABS,
  COMMENT_TONES,
  buildCommentsQuery,
  commentAuditEvents,
  commentCan,
  commentDraftBody,
  draftSavedToast,
  mergeCommentPage,
  normalizeCommentTone,
  replyCounter,
  safeExternalUrl,
  type CommentAction,
  type CommentTab,
  type CommentTone,
} from '@/lib/comments-model'
import { CHANNELS, channelLabel } from '@/lib/channels'
import { isCurrentToken, isSameSelection, nextToken, type RequestToken } from '@/lib/async-guard'
import { humanError } from '@/lib/errors'
import { isUnauthorized, notifySessionExpired } from '@/lib/session-expiry'
import { readSearchQuery, withSearchQuery } from '@/lib/global-search'
import { formatDateTime } from '@/lib/format'
import { platformLabel } from '@/lib/platforms'
import { isInProgressStatus } from '@/lib/status'
import { useAutoRefresh } from '@/lib/use-auto-refresh'
import { useDebouncedValue } from '@/lib/use-debounced-value'

type ConfirmAction = 'approve' | 'ignore' | 'spam'

const SUCCESS_MESSAGE: Record<CommentAction, string> = {
  draft: 'Bozza salvata.',
  approve: 'Risposta approvata: invio avviato.',
  ignore: 'Commento ignorato.',
  spam: 'Commento segnato come spam.',
}

async function jget(url: string) {
  return fetch(url).then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
}

async function jpost(url: string, body?: unknown) {
  const init: RequestInit = { method: 'POST' }
  if (body !== undefined) {
    init.headers = { 'Content-Type': 'application/json' }
    init.body = JSON.stringify(body)
  }
  return fetch(url, init).then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
}

export default function CommentsPage() {
  const router = useRouter()
  const searchParams = useSearchParams()
  const urlQuery = readSearchQuery(searchParams.toString())
  const [tab, setTab] = useState<CommentTab>('todo')
  const [platforms, setPlatforms] = useState<string[]>([])
  const [channel, setChannel] = useState('')
  const [category, setCategory] = useState('')
  // Il campo categoria è testo libero: si applica dopo la pausa, non a ogni tasto.
  const debouncedCategory = useDebouncedValue(category, 300)
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [query, setQuery] = useState(urlQuery)
  const [appliedQuery, setAppliedQuery] = useState(urlQuery)
  const [items, setItems] = useState<any[]>([])
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [err, setErr] = useState('')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detail, setDetail] = useState<any>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [reply, setReply] = useState('')
  const [tone, setTone] = useState<CommentTone>('auto')
  const [pendingAction, setPendingAction] = useState('')
  const [confirmAction, setConfirmAction] = useState<ConfirmAction | null>(null)
  const [actionError, setActionError] = useState('')
  const [toast, setToast] = useState<Omit<ToastItem, 'id'> | null>(null)
  const [narrow, setNarrow] = useState(false)
  const selectedIdRef = useRef<string | null>(null)
  const listToken = useRef<RequestToken>({ current: 0 })
  // True quando l'utente ha aperto altre pagine con «Carica altri».
  const extraLoaded = useRef(false)
  const detailToken = useRef<RequestToken>({ current: 0 })

  // Aggiorna il ref insieme allo stato: le risposte async leggono sempre la selezione attuale.
  const selectComment = useCallback((id: string | null) => {
    selectedIdRef.current = id
    setSelectedId(id)
  }, [])

  useEffect(() => {
    const media = window.matchMedia('(max-width: 1023px)')
    const update = () => setNarrow(media.matches)
    update()
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [])

  useEffect(() => {
    if (!toast) return
    const timer = setTimeout(() => setToast(null), 5000)
    return () => clearTimeout(timer)
  }, [toast])

  // Ricerca globale della topbar: l'URL (?q=…) resta la fonte della ricerca applicata,
  // anche quando cambia da un link, dai pulsanti indietro/avanti o da «Azzera filtri».
  useEffect(() => {
    setQuery(urlQuery)
    setAppliedQuery(urlQuery)
  }, [urlQuery])

  /** Allinea l'URL alla ricerca (q vuota = parametro rimosso). */
  function updateUrlQuery(value: string) {
    router.replace(withSearchQuery('comments', searchParams.toString(), value), { scroll: false })
  }

  const load = useCallback(
    async (cursor?: string, options: { silent?: boolean } = {}) => {
      const silent = Boolean(options.silent)
      const token = nextToken(listToken.current)
      if (cursor) {
        setLoadingMore(true)
        extraLoaded.current = true
      } else if (!silent) {
        setLoading(true)
        extraLoaded.current = false
      }
      setErr('')
      const qs = buildCommentsQuery({ tab, platforms, channel, category: debouncedCategory, from, to, q: appliedQuery, cursor, limit: 50 })
      const json = await jget(`/api/gui/comments?${qs}`)
      if (!isCurrentToken(listToken.current, token)) return
      if (json.ok) {
        const list: any[] = json.data?.items || []
        if (silent) {
          if (extraLoaded.current) {
            // Refresh in background con pagine extra aperte: unisce la prima
            // pagina a quella già vista senza perderle né duplicarle.
            setItems((previous) => mergeCommentPage(previous, list))
            // Un cursore già avanzato resta valido: non riportarlo alla prima pagina.
            setNextCursor((previous) => previous ?? (json.data?.next_cursor || null))
          } else {
            // Nessuna pagina extra: la prima pagina è tutto, quindi si riallinea
            // lista e cursore (niente commenti spariti, ordine del backend).
            setItems(list)
            setNextCursor(json.data?.next_cursor || null)
          }
        } else {
          // Anche la pagina successiva passa dal merge: il cursor a offset può
          // ripetere un elemento già in lista.
          setItems((previous) => (cursor ? mergeCommentPage(previous, list) : list))
          setNextCursor(json.data?.next_cursor || null)
        }
      } else {
        setErr(json.error || 'Errore')
        if (!cursor && !silent) setItems([])
        if (isUnauthorized(json.error)) notifySessionExpired()
      }
      if (!silent) {
        setLoading(false)
        setLoadingMore(false)
      }
    },
    [tab, platforms, channel, debouncedCategory, from, to, appliedQuery],
  )

  useEffect(() => {
    void load()
  }, [load])

  const loadDetail = useCallback(async (id: string) => {
    const token = nextToken(detailToken.current)
    setDetailLoading(true)
    const json = await jget(`/api/gui/comments/${encodeURIComponent(id)}`)
    // Scarta la risposta se è arrivata una richiesta più recente o se la selezione è cambiata.
    if (!isCurrentToken(detailToken.current, token) || !isSameSelection(id, selectedIdRef.current)) return
    if (json.ok) setDetail(json.data)
    else if (isUnauthorized(json.error)) notifySessionExpired()
    else setToast({ tone: 'error', message: humanError(json.error).message })
    setDetailLoading(false)
  }, [])

  /** Ricarica silenziosa di lista e dettaglio aperto: usata da [Aggiorna] e da D-08. */
  const refreshInPlace = useCallback(async () => {
    await load(undefined, { silent: true })
    if (selectedIdRef.current) await loadDetail(selectedIdRef.current)
  }, [load, loadDetail])

  useEffect(() => {
    if (!selectedId) {
      setDetail(null)
      setReply('')
      setTone('auto')
      return
    }
    // Svuota subito la bozza: niente testo del commento precedente sul nuovo id.
    setReply('')
    setTone('auto')
    void loadDetail(selectedId)
  }, [selectedId, loadDetail])

  useEffect(() => {
    if (!detail?.id || !isSameSelection(detail.id, selectedId)) return
    setReply(String(detail.reply_text || ''))
    setTone(normalizeCommentTone(detail.tone))
  }, [detail?.id, detail?.reply_text, detail?.tone, selectedId])

  const selected = items.find((item) => String(item.id) === String(selectedId)) || detail
  const externalUrl = selected ? safeExternalUrl(selected.url) : null
  // D-08: auto-refresh solo se nella vista c'è un invio ancora in corso.
  const hasInProgress =
    items.some((item) => String(item.send_state || '') === 'dispatching' || isInProgressStatus(item.status)) ||
    String(detail?.send_state || '') === 'dispatching' ||
    isInProgressStatus(detail?.status)
  const { refreshNow } = useAutoRefresh({
    enabled: hasInProgress,
    // Non sovrapporre il refresh automatico a una richiesta già in corso.
    onRefresh: () => {
      if (!loading && !loadingMore && !detailLoading) return refreshInPlace()
    },
  })

  async function runAction(action: CommentAction) {
    if (!selectedId || pendingAction) return
    const targetId = selectedId
    if (action === 'draft' || action === 'approve') {
      if (!reply.trim()) {
        setToast({ tone: 'error', message: 'Scrivi una risposta prima di continuare.' })
        return
      }
      if (replyCounter(reply).over) {
        setToast({ tone: 'error', message: 'La risposta supera i 1000 caratteri.' })
        return
      }
    }
    setPendingAction(action)
    setActionError('')
    let result: any = { ok: true }
    // Approvare invia il testo già salvato: se editor o tono sono cambiati, salvo prima la bozza.
    const toneChanged = tone !== String(detail?.tone || 'auto')
    if (action === 'approve' && (reply.trim() !== String(detail?.reply_text || '').trim() || toneChanged)) {
      result = await jpost(`/api/gui/comments/${encodeURIComponent(targetId)}/draft`, commentDraftBody(reply, tone))
    }
    if (result.ok) {
      const body = action === 'draft' ? commentDraftBody(reply, tone) : undefined
      result = await jpost(`/api/gui/comments/${encodeURIComponent(targetId)}/${action}`, body)
    }
    setPendingAction('')
    if (result.ok) {
      const message = result.data?.already
        ? 'Azione già eseguita.'
        : action === 'draft'
          ? draftSavedToast(result.data?.tone)
          : SUCCESS_MESSAGE[action]
      setToast({ tone: 'success', message })
      setConfirmAction(null)
      await load()
      // Ricarica il dettaglio solo se l'utente è ancora su quel commento.
      if (isSameSelection(targetId, selectedIdRef.current)) await loadDetail(targetId)
    } else {
      if (isUnauthorized(result.error)) {
        // La bozza (reply/tono) e la selezione restano: si riprende dopo il login.
        setConfirmAction(null)
        setActionError('')
        notifySessionExpired()
        return
      }
      const message = humanError(result.error).message
      setActionError(message)
      setToast({ tone: 'error', message })
    }
  }

  function resetFilters() {
    setPlatforms([])
    setChannel('')
    setCategory('')
    setFrom('')
    setTo('')
    setQuery('')
    setAppliedQuery('')
    updateUrlQuery('')
  }

  const detailView = selected ? (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h2 className="break-words font-medium text-mc-text [overflow-wrap:anywhere]">{selected.author || 'Autore sconosciuto'}</h2>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-mc-text-3">
            <PlatformBadge platform={selected.platform || 'youtube'} />
            {selected.channel && <span>Canale {channelLabel(selected.channel)}</span>}
            {selected.category && <span>Categoria {selected.category}</span>}
            {selected.created_at && <span>{formatDateTime(selected.created_at)}</span>}
          </div>
        </div>
        <StatusBadge status={selected.status} />
      </div>

      {selected.send_state === 'error' && (
        <div role="alert" className="rounded-md border border-mc-bad bg-[var(--mc-bad-bg)] p-2 text-sm text-mc-bad">
          L’invio non è partito. Puoi riprovare con «Approva e avvia invio».
        </div>
      )}

      {selected.send_state === 'unknown_sent' && (
        <div role="alert" className="rounded-md border border-mc-warn bg-[var(--mc-warn-bg)] p-2 text-sm text-mc-warn">
          Invio esterno incerto: il commento potrebbe essere già stato pubblicato. Verifica sulla piattaforma prima di
          forzare un nuovo invio: non viene reinviato automaticamente.
        </div>
      )}

      <section>
        <h3 className="mb-1 text-sm font-medium text-mc-text">Commento originale</h3>
        <blockquote className="whitespace-pre-wrap break-words [overflow-wrap:anywhere] rounded-md border-l-2 border-mc-border-strong bg-mc-surface-2 p-3 text-sm text-mc-text-2">
          {selected.original_comment || 'Testo non disponibile.'}
        </blockquote>
        {externalUrl && (
          <a href={externalUrl} target="_blank" rel="noreferrer" className="link-touch mt-2 text-sm">
            Apri il video su {platformLabel(selected.platform || 'youtube')} ↗
          </a>
        )}
      </section>

      {selected.reason_it && (
        <section>
          <h3 className="mb-1 text-sm font-medium text-mc-text">Perché è in coda</h3>
          <p className="break-words text-sm text-mc-text-2 [overflow-wrap:anywhere]">{selected.reason_it}</p>
        </section>
      )}

      <ToneSelector
        options={COMMENT_TONES}
        value={tone}
        onChange={(id) => setTone(id as CommentTone)}
        legend="Tono della risposta"
        name="comment-tone"
        disabled={Boolean(pendingAction)}
      />

      <ReplyEditor
        value={reply}
        onChange={setReply}
        platform={platformLabel(selected.platform || 'youtube')}
        can={{
          draft: commentCan(selected, 'draft'),
          approve: commentCan(selected, 'approve'),
          ignore: commentCan(selected, 'ignore'),
          spam: commentCan(selected, 'spam'),
        }}
        pendingAction={pendingAction}
        onSaveDraft={() => void runAction('draft')}
        onApprove={() => setConfirmAction('approve')}
        onIgnore={() => setConfirmAction('ignore')}
        onSpam={() => setConfirmAction('spam')}
      />

      <section>
        <h3 className="mb-2 text-sm font-medium text-mc-text">Cronologia</h3>
        <Timeline events={commentAuditEvents(selected)} />
      </section>
    </div>
  ) : detailLoading ? (
    <SkeletonList rows={2} />
  ) : (
    <EmptyState title="Nessun commento selezionato" description="Scegli una riga dall’elenco per vedere il commento e la risposta." />
  )

  const confirmInfo = confirmAction
    ? {
        approve: {
          title: 'Conferma invio risposta',
          summary: `Stai per inviare la risposta a ${selected?.author || 'questo autore'} su ${platformLabel(selected?.platform || 'youtube')}.`,
          consequences: 'Il job di invio esistente parte subito. Non è annullabile da qui.',
          label: 'Approva e invia',
        },
        ignore: {
          title: 'Ignora commento',
          summary: 'Il commento esce dalla coda e non riceverà risposta.',
          consequences: 'Puoi ritrovarlo nella tab Ignorati.',
          label: 'Ignora',
        },
        spam: {
          title: 'Segna come spam',
          summary: 'Il commento viene spostato nella tab Spam.',
          consequences: 'La risposta non verrà inviata.',
          label: 'Segna spam',
        },
      }[confirmAction]
    : null

  return (
    <Shell title="Commenti">
      <ToastRegion toasts={toast ? [{ id: 'comments', ...toast }] : []} onDismiss={() => setToast(null)} />
      <Tabs
        label="Coda dei commenti"
        tabs={COMMENT_TABS.map((entry) => ({ id: entry.id, label: entry.label }))}
        active={tab}
        onChange={(id) => {
          setTab(id as CommentTab)
          selectComment(null)
        }}
        panelId="comments-panel"
      />

      <div id="comments-panel" role="tabpanel" aria-labelledby={`tab-${tab}`} tabIndex={0} className="mt-4">
        <FilterBar
          chips={[
            { id: 'youtube', label: 'YouTube' },
            { id: 'tiktok', label: 'TikTok' },
            { id: 'instagram', label: 'Instagram' },
          ]}
          active={platforms}
          onChange={setPlatforms}
          onReset={resetFilters}
          dirty={platforms.length > 0 || Boolean(channel || category || from || to || appliedQuery)}
          resultCount={items.length}
          label="Filtra commenti"
        >
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <label className="label" htmlFor="comments-channel">
                Canale
              </label>
              <select id="comments-channel" className="input" value={channel} onChange={(event) => setChannel(event.target.value)}>
                <option value="">Tutti</option>
                {CHANNELS.map((c) => <option key={c.slug} value={c.slug}>{c.label}</option>)}
              </select>
            </div>
            <div>
              <label className="label" htmlFor="comments-category">
                Categoria
              </label>
              <input id="comments-category" className="input" value={category} onChange={(event) => setCategory(event.target.value)} placeholder="es. hype_feedback" />
            </div>
            <div>
              <label className="label" htmlFor="comments-from">
                Dal
              </label>
              <input id="comments-from" className="input" type="date" value={from} onChange={(event) => setFrom(event.target.value)} />
            </div>
            <div>
              <label className="label" htmlFor="comments-to">
                Al
              </label>
              <input id="comments-to" className="input" type="date" value={to} onChange={(event) => setTo(event.target.value)} />
            </div>
            <form
              role="search"
              className="flex items-end gap-2 sm:col-span-2 lg:col-span-4"
              onSubmit={(event) => {
                event.preventDefault()
                const value = query.trim()
                setAppliedQuery(value)
                updateUrlQuery(value)
              }}
            >
              <div className="min-w-0 flex-1">
                <label className="label" htmlFor="comments-search">
                  Cerca nei commenti
                </label>
                <input
                  id="comments-search"
                  className="input"
                  type="search"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="Autore, testo, motivo…"
                />
              </div>
              <Button type="submit" variant="secondary">
                Cerca
              </Button>
            </form>
          </div>
        </FilterBar>

        <div className="mb-3 flex flex-wrap items-center gap-2">
          <Button variant="secondary" onClick={refreshNow}>
            Aggiorna
          </Button>
          {hasInProgress && (
            <span role="status" className="text-xs text-mc-text-3">
              Aggiornamento automatico ogni 15 s
            </span>
          )}
        </div>

        {appliedQuery && (
          <p aria-live="polite" className="sr-only">
            {loading ? 'Ricerca in corso…' : `${items.length} risultati per «${appliedQuery}»${nextCursor ? ', altri disponibili' : ''}`}
          </p>
        )}
        {err && <ErrorBanner error={err} onRetry={() => load()} />}
        {loading && items.length === 0 && <SkeletonList rows={4} />}
        {!loading && !err && items.length === 0 && (
          appliedQuery ? (
            <EmptyState
              title="Nessun commento trovato"
              description={`Nessun commento corrisponde a «${appliedQuery}». Prova un’altra parola o azzera i filtri.`}
            />
          ) : (
            <EmptyState
              title={tab === 'todo' ? 'Nessun commento da gestire' : 'Nessun commento in questa coda'}
              description={tab === 'todo' ? 'La inbox è vuota. 🎉' : 'Cambia tab o azzera i filtri.'}
            />
          )
        )}

        <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
          <section aria-label="Elenco commenti" className="min-w-0 space-y-2">
            {items.map((item: any) => (
              <CommentCard
                key={String(item.id)}
                comment={{
                  id: String(item.id),
                  author: item.author || 'Autore sconosciuto',
                  platform: item.platform || 'youtube',
                  excerpt: item.original_comment || '',
                  videoTitle: item.video_id ? `Video ${item.video_id}` : '',
                  age: formatDateTime(item.created_at),
                  category: item.category || '',
                  status: item.status,
                  unread: String(item.status) === 'pending',
                }}
                selected={String(item.id) === String(selectedId)}
                onSelect={selectComment}
              />
            ))}
            {nextCursor && (
              <Button variant="secondary" className="w-full" loading={loadingMore} loadingLabel="Caricamento…" onClick={() => void load(nextCursor)}>
                Carica altri
              </Button>
            )}
          </section>

          <aside aria-label="Dettaglio commento" className="hidden lg:block">
            <div className="card sticky top-20">{detailView}</div>
          </aside>
        </div>
      </div>

      {narrow && (
        <Drawer open={Boolean(selectedId)} onClose={() => selectComment(null)} title="Dettaglio commento" side="right" widthClass="w-full max-w-xl">
          {detailView}
        </Drawer>
      )}

      {confirmInfo && (
        <ConfirmSheet
          open
          title={confirmInfo.title}
          summary={confirmInfo.summary}
          consequences={confirmInfo.consequences}
          confirmLabel={confirmInfo.label}
          pending={Boolean(pendingAction)}
          error={actionError || undefined}
          onConfirm={() => confirmAction && void runAction(confirmAction)}
          onCancel={() => {
            setConfirmAction(null)
            setActionError('')
          }}
        >
          {confirmAction === 'approve' && reply && (
            <div className="max-h-32 overflow-auto whitespace-pre-wrap rounded-md border border-mc-border bg-mc-surface-2 p-2 text-xs text-mc-text-2">
              {reply}
            </div>
          )}
        </ConfirmSheet>
      )}
    </Shell>
  )
}
