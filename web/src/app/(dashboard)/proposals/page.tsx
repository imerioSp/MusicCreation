'use client'
import { channelLabel } from '@/lib/channels'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Link from 'next/link'
import { useRouter, useSearchParams } from 'next/navigation'
import { ActionBar, type ProposalAction } from '@/components/ActionBar'
import { PlatformStatusList } from '@/components/PlatformStatusList'
import { ProposalStepper } from '@/components/ProposalStepper'
import { Shell } from '@/components/Shell'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'
import { StatusBadge } from '@/components/StatusBadge'
import { Button } from '@/components/ui/Button'
import { Drawer } from '@/components/ui/Drawer'
import { FilterBar } from '@/components/ui/FilterBar'
import { PlatformBadge } from '@/components/ui/PlatformBadge'
import { ProposalRow } from '@/components/ui/ProposalRow'
import { Tabs } from '@/components/ui/Tabs'
import { Timeline } from '@/components/ui/Timeline'
import { ToastRegion, type ToastItem } from '@/components/ui/Toast'
import { SafeAction, type SafeActionResult } from '@/components/SafeAction'
import { isCurrentToken, nextToken, type RequestToken } from '@/lib/async-guard'
import { humanError } from '@/lib/errors'
import { isUnauthorized, notifySessionExpired } from '@/lib/session-expiry'
import {
  PROPOSAL_BUCKETS,
  filterProposals,
  mergeProposalPage,
  mergeProposals,
  normalizeProposals,
  proposalAuditEvents,
  proposalBucketCounts,
  sortProposals,
  type NormalizedProposal,
  type ProposalBucket,
  type ProposalSource,
} from '@/lib/proposals-model'
import { readSearchQuery, withSearchQuery } from '@/lib/global-search'
import { proposalFollowUp, type FlowLink } from '@/lib/flow'
import { hasInProgressPlatform } from '@/lib/platforms'
import { isInProgressStatus } from '@/lib/status'
import { useAutoRefresh } from '@/lib/use-auto-refresh'

type SourceTab = 'all' | ProposalSource

const SOURCE_TABS: { id: SourceTab; label: string }[] = [
  { id: 'all', label: 'Tutte' },
  { id: 'social', label: 'Social' },
  { id: 'youtube', label: 'YouTube' },
  { id: 'mail', label: 'Mail' },
  { id: 'music', label: 'Musica' },
]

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

type FetchSpec = { key: string; path: string; params?: Record<string, string>; source: ProposalSource; typeLabel: string; ytType?: string }

/** Dimensione pagina per sorgente: 200 come il default legacy del backend. */
const PAGE_LIMIT = 200

/** Sorgenti caricate per la tab attiva (una FetchSpec per endpoint). */
function proposalSpecs(source: SourceTab): FetchSpec[] {
  const specs: FetchSpec[] = []
  if (source === 'all' || source === 'social') specs.push({ key: 'social', path: '/api/gui/social/proposals', source: 'social', typeLabel: 'Social' })
  if (source === 'all' || source === 'youtube') {
    for (const type of ['audit', 'schedule', 'playlist']) {
      specs.push({ key: `youtube:${type}`, path: '/api/gui/youtube/proposals', params: { type }, source: 'youtube', typeLabel: `YouTube ${type}`, ytType: type })
    }
  }
  if (source === 'all' || source === 'mail') specs.push({ key: 'mail', path: '/api/gui/mail/pending', source: 'mail', typeLabel: 'Mail' })
  if (source === 'all' || source === 'music') specs.push({ key: 'music', path: '/api/gui/music/ideas', source: 'music', typeLabel: 'Musica' })
  return specs
}

/**
 * URL di una pagina: mantiene la query attiva e aggiunge cursore e limite per le
 * sorgenti paginabili (la posta restituisce già tutto in un colpo).
 */
function specUrl(spec: FetchSpec, query: string, cursor?: string): string {
  const params = new URLSearchParams(spec.params)
  if (spec.key !== 'mail') {
    params.set('limit', String(PAGE_LIMIT))
    if (query) params.set('q', query)
    if (cursor) params.set('cursor', cursor)
  }
  const qs = params.toString()
  return qs ? `${spec.path}?${qs}` : spec.path
}

export default function ProposalsPage() {
  const router = useRouter()
  const searchParams = useSearchParams()
  const urlQuery = readSearchQuery(searchParams.toString())
  const [source, setSource] = useState<SourceTab>('all')
  const [items, setItems] = useState<NormalizedProposal[]>([])
  const [cursors, setCursors] = useState<Record<string, string>>({})
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [err, setErr] = useState('')
  const [errFromMore, setErrFromMore] = useState(false)
  const [buckets, setBuckets] = useState<ProposalBucket[]>([])
  const [archiveOnly, setArchiveOnly] = useState(false)
  const [query, setQuery] = useState(urlQuery)
  const [appliedQuery, setAppliedQuery] = useState(urlQuery)
  const [selectedKey, setSelectedKey] = useState<string | null>(null)
  const [note, setNote] = useState('')
  const [toast, setToast] = useState<Omit<ToastItem, 'id'> | null>(null)
  const [nextStep, setNextStep] = useState<FlowLink | null>(null)
  const [bulkError, setBulkError] = useState('')
  const listToken = useRef<RequestToken>({ current: 0 })
  // Chiavi arrivate con «Carica altri», con la spec e il cursore della pagina che
  // le ha servite: il refresh silenzioso rifetcha quelle pagine per accorgersi di
  // una proposta eliminata oltre la prima e potarne la chiave.
  const extraKeys = useRef<Map<string, { specKey: string; cursor: string }>>(new Map())

  const load = useCallback(async (options: { silent?: boolean } = {}) => {
    const silent = Boolean(options.silent)
    const token = nextToken(listToken.current)
    if (!silent) {
      setLoading(true)
      setLoadingMore(false)
      // Niente dati della tab/ricerca precedente mentre arriva la nuova risposta.
      setItems([])
      setCursors({})
      extraKeys.current.clear()
    }
    setErr('')
    setErrFromMore(false)
    const specs = proposalSpecs(source)
    const results = await Promise.all(specs.map(async (spec) => ({ spec, json: await jget(specUrl(spec, appliedQuery)) })))
    // Ignora il risultato se nel frattempo è partita una richiesta più recente (tab o filtri cambiati).
    if (!isCurrentToken(listToken.current, token)) return
    const collected: NormalizedProposal[] = []
    const errors: string[] = []
    const next: Record<string, string> = {}
    const failed = new Set<string>()
    for (const { spec, json } of results) {
      if (json.ok) {
        collected.push(...normalizeProposals(spec.source, json.data, { typeLabel: spec.typeLabel, ytType: spec.ytType }))
        const cursor = String(json.data?.next_cursor || '')
        if (cursor) next[spec.key] = cursor
      } else {
        if (isUnauthorized(json.error)) {
          // Sessione scaduta: un solo avviso, senza accumulare errori dei bucket successivi.
          notifySessionExpired()
          if (!silent) setLoading(false)
          return
        }
        failed.add(spec.key)
        errors.push(`${spec.typeLabel}: ${humanError(json.error).message}`)
      }
    }
    if (silent) {
      // Refresh in background: unisce i dati freschi a quelli già caricati, senza
      // perdere le pagine aperte con «Carica altri» né far lampeggiare la lista.
      // Le pagine extra vengono rifetchate: una proposta eliminata oltre la prima
      // pagina non resta in lista e i cursori restano allineati.
      const specsByKey = new Map(specs.map((spec) => [spec.key, spec]))
      const exhausted = new Set<string>()
      const pages = new Map<string, { spec: FetchSpec; cursor: string }>()
      for (const { specKey, cursor } of extraKeys.current.values()) {
        // Sorgente in errore: conserva le pagine già caricate.
        if (failed.has(specKey)) continue
        // Sorgente letta e ormai esaurita: le sue pagine extra non esistono più.
        if (!next[specKey]) {
          exhausted.add(specKey)
          continue
        }
        const spec = specsByKey.get(specKey)
        if (spec) pages.set(`${specKey}\u0000${cursor}`, { spec, cursor })
      }
      const toRefetch = [...pages.values()]
      const extraResults = toRefetch.length
        ? await Promise.all(
            toRefetch.map(async ({ spec, cursor }) => ({ spec, cursor, json: await jget(specUrl(spec, appliedQuery, cursor)) })),
          )
        : []
      // Un'altra richiesta può essere partita durante i rifetch: scarta tutto.
      if (!isCurrentToken(listToken.current, token)) return
      for (const [key, owner] of extraKeys.current) if (exhausted.has(owner.specKey)) extraKeys.current.delete(key)
      const refetched = new Map<string, { item: NormalizedProposal; cursor: string }[]>()
      const tailCursors = new Map<string, string | null>()
      const refetchFailed = new Set<string>()
      for (const { spec, cursor: pageCursor, json } of extraResults) {
        if (!json.ok) {
          if (isUnauthorized(json.error)) {
            notifySessionExpired()
            return
          }
          // Errore temporaneo: conserva le chiavi e il cursore precedenti.
          refetchFailed.add(spec.key)
          continue
        }
        const page = normalizeProposals(spec.source, json.data, { typeLabel: spec.typeLabel, ytType: spec.ytType })
        const loaded = refetched.get(spec.key) || []
        for (const item of page) loaded.push({ item, cursor: pageCursor })
        refetched.set(spec.key, loaded)
        tailCursors.set(spec.key, String(json.data?.next_cursor || '') || null)
      }
      const extraFresh: NormalizedProposal[] = []
      for (const [specKey, page] of refetched) {
        // Una pagina della sorgente è fallita: non potare nulla a metà.
        if (refetchFailed.has(specKey)) continue
        for (const [key, owner] of extraKeys.current) if (owner.specKey === specKey) extraKeys.current.delete(key)
        for (const { item, cursor } of page) {
          extraKeys.current.set(item.key, { specKey, cursor })
          extraFresh.push(item)
        }
        const tail = tailCursors.get(specKey)
        if (tail) next[specKey] = tail
        else delete next[specKey]
      }
      const extras = new Set(extraKeys.current.keys())
      const incoming = mergeProposals(collected, extraFresh)
      setItems((previous) => sortProposals(mergeProposalPage(previous, incoming, extras)))
      setCursors((previous) => {
        const merged = { ...next }
        // Una sorgente in errore non deve perdere il cursore che aveva.
        for (const key of failed) if (previous[key]) merged[key] = previous[key]
        return merged
      })
    } else {
      setItems(sortProposals(collected))
      setCursors(next)
    }
    if (errors.length > 0) setErr(errors.join(' '))
    if (!silent) setLoading(false)
  }, [source, appliedQuery])

  const loadMore = useCallback(async () => {
    const entries = Object.entries(cursors)
    if (entries.length === 0 || loadingMore) return
    const token = nextToken(listToken.current)
    setLoadingMore(true)
    setErr('')
    setErrFromMore(false)
    const specs = proposalSpecs(source)
    const results = await Promise.all(
      entries.map(async ([key, cursor]) => {
        const spec = specs.find((entry) => entry.key === key)
        return spec ? { spec, cursor, json: await jget(specUrl(spec, appliedQuery, cursor)) } : null
      }),
    )
    if (!isCurrentToken(listToken.current, token)) return
    const collected: NormalizedProposal[] = []
    const errors: string[] = []
    const next: Record<string, string> = {}
    for (const result of results) {
      if (!result) continue
      const { spec, cursor: usedCursor, json } = result
      if (json.ok) {
        const page = normalizeProposals(spec.source, json.data, { typeLabel: spec.typeLabel, ytType: spec.ytType })
        collected.push(...page)
        // Ricorda la pagina di provenienza: il refresh silenzioso la rifetcha.
        for (const item of page) extraKeys.current.set(item.key, { specKey: spec.key, cursor: usedCursor })
        const cursor = String(json.data?.next_cursor || '')
        if (cursor) next[spec.key] = cursor
      } else {
        if (isUnauthorized(json.error)) {
          notifySessionExpired()
          setLoadingMore(false)
          return
        }
        // Tieni il cursore attuale: il bottone può ritentare la stessa pagina.
        next[spec.key] = cursors[spec.key]
        errors.push(`${spec.typeLabel}: ${humanError(json.error).message}`)
      }
    }
    setItems((previous) => sortProposals(mergeProposals(previous, collected)))
    setCursors(next)
    if (errors.length > 0) {
      setErr(errors.join(' '))
      setErrFromMore(true)
    }
    setLoadingMore(false)
  }, [cursors, source, appliedQuery, loadingMore])

  useEffect(() => {
    void load()
  }, [load])

  // Ricerca globale della topbar: l'URL (?q=…) resta la fonte della ricerca applicata,
  // anche quando cambia da un link, dai pulsanti indietro/avanti o da «Azzera filtri».
  useEffect(() => {
    setQuery(urlQuery)
    setAppliedQuery(urlQuery)
  }, [urlQuery])

  /** Allinea l'URL alla ricerca (q vuota = parametro rimosso). */
  function updateUrlQuery(value: string) {
    router.replace(withSearchQuery('proposals', searchParams.toString(), value), { scroll: false })
  }

  useEffect(() => {
    if (!toast) return
    const timer = setTimeout(() => setToast(null), 5000)
    return () => clearTimeout(timer)
  }, [toast])

  useEffect(() => {
    setNote('')
  }, [selectedKey])

  const selected = items.find((item) => item.key === selectedKey) || null
  const filtered = filterProposals(items, { buckets, query: appliedQuery, archiveOnly })
  // Solo ciò che l'utente vede in lista: l'azione bulk non deve toccare
  // proposte nascoste da un filtro (bucket, archivio, ricerca).
  const youtubePendingAudit = filtered.filter(
    (item) => item.kind === 'youtube' && item.ytType === 'audit' && item.status === 'pending' && !item.archived,
  )
  const counts = useMemo(() => proposalBucketCounts(items, { archiveOnly, query: appliedQuery }), [items, archiveOnly, appliedQuery])
  const hasMore = Object.keys(cursors).length > 0
  // D-08: auto-refresh solo se nella vista c'è almeno un elemento in corso.
  const hasInProgress = filtered.some((item) => isInProgressStatus(item.status) || hasInProgressPlatform(item.raw))
  const { refreshNow } = useAutoRefresh({
    enabled: hasInProgress,
    // Un refresh silenzioso mentre «Carica altri» è in volo invaliderebbe quella
    // pagina e lascerebbe il bottone in caricamento: si salta il giro.
    onRefresh: () => {
      if (loadingMore) return
      return load({ silent: true })
    },
  })

  async function runAction(action: ProposalAction, platforms?: string[], actionNote?: string): Promise<SafeActionResult> {
    if (!selected) return { ok: false, error: 'not_found' }
    const id = encodeURIComponent(selected.id)
    let url = ''
    let body: unknown
    if (selected.kind === 'social') {
      const path = action === 'approve' ? 'apply' : action
      url = `/api/gui/social/proposals/${id}/${path}`
      if (action === 'retry') body = { platforms: platforms || [] }
      if (action === 'reapprove') body = { note: actionNote || note || undefined }
    } else if (selected.kind === 'youtube') {
      const path = action === 'approve' ? 'apply' : action
      url = `/api/gui/youtube/proposals/${id}/${path}?type=${selected.ytType || 'audit'}`
      if (action === 'retry') body = { platforms: platforms || [] }
      if (action === 'reapprove') body = { note: actionNote || note || undefined }
    } else if (selected.kind === 'mail' || selected.kind === 'unsub') {
      const kind = selected.kind === 'unsub' ? 'unsub' : 'mail'
      const path = action === 'approve' ? 'approve' : 'discard'
      url = `/api/gui/mail/${kind}/${id}/${path}`
    } else {
      const path = action === 'approve' ? 'approve' : action === 'ignore' ? 'reject' : action
      url = `/api/gui/music/ideas/${id}/${path}`
    }

    const json = await jpost(url, body)
    if (!json.ok) {
      // Un solo canale di errore: lo mostra il dialog di SafeAction con il valore ritornato.
      return { ok: false, error: json.error || humanError(json.error).message }
    }
    setToast({ tone: 'success', message: json.data?.already ? 'Azione già eseguita.' : 'Azione completata.' })
    setSelectedKey(null)
    setNextStep(proposalFollowUp(selected.kind))
    await load()
    return { ok: true }
  }

  /**
   * Approva o scarta in un colpo solo tutte le proposte YouTube (tipo audit,
   * cioè quelle generate da /ytaudit full) ancora in attesa tra quelle già
   * caricate in lista. Il backend esegue l'operazione su ogni proposta e
   * restituisce il conteggio degli esiti.
   */
  async function bulkRun(action: 'apply' | 'ignore'): Promise<SafeActionResult> {
    const targets = youtubePendingAudit
    if (targets.length === 0) return { ok: false, error: 'Nessuna proposta YouTube in attesa da gestire.' }
    setBulkError('')
    const json = await jpost(`/api/gui/youtube/proposals/bulk?type=audit`, {
      action,
      ids: targets.map((item) => item.id),
    })
    const verb = action === 'apply' ? 'approvate' : 'scartate'
    const data = json.data as { applied?: number; ignored?: number; requested?: number; ok?: boolean; error?: string } | undefined
    if (!json.ok) {
      const done = (json.applied ?? 0) + (json.ignored ?? 0)
      const message = (done > 0 ? `${verb[0].toUpperCase() + verb.slice(1)} ${done} su ${targets.length}: ` : '') + humanError(json.error).message
      setBulkError(message)
      return { ok: false, error: json.error || humanError(json.error).message }
    }
    // L'esito vero viene dal servizio: applied/ignored, non il numero inviato.
    const done = (data?.applied ?? 0) + (data?.ignored ?? 0)
    const requested = data?.requested ?? targets.length
    const failed = Math.max(0, requested - done)
    if (data && data.ok === false) {
      setToast({ tone: 'error', message: `Proposte ${verb}: ${done} su ${requested}. ${humanError(data.error).message}` })
    } else if (failed > 0) {
      setToast({ tone: 'error', message: `Proposte ${verb}: ${done} su ${requested}. ${failed} non gestite: riprova.` })
    } else {
      setToast({ tone: 'success', message: `Proposte ${verb}: ${done}.` })
    }
    setSelectedKey(null)
    await load()
    return { ok: true }
  }

  const followUp = selected ? proposalFollowUp(selected.kind) : null

  const detail = selected ? (
    <div className="space-y-4">
      <ProposalStepper status={selected.status} />
      {followUp && (
        <p className="text-sm">
          <Link href={followUp.href} className="link-touch">{followUp.label} →</Link>{' '}
          <span className="text-xs text-mc-text-3">{followUp.hint}</span>
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="min-w-0 break-words font-medium text-mc-text">{selected.title}</h3>
        <StatusBadge status={selected.status} />
        <PlatformBadge platform={selected.platform} />
      </div>
      <div className="text-xs text-mc-text-3">
        {[selected.typeLabel, channelLabel(selected.channel), selected.date].filter(Boolean).join(' · ')}
      </div>
      {selected.preview && (
        <section>
          <h4 className="mb-1 text-sm font-medium text-mc-text">Anteprima</h4>
          <div className="max-h-56 overflow-auto whitespace-pre-wrap rounded-md border border-mc-border bg-mc-surface-2 p-3 text-xs text-mc-text-2">
            {selected.preview}
          </div>
        </section>
      )}
      <PlatformStatusList item={selected.raw} />
      {(selected.kind === 'social' || selected.kind === 'youtube') && (
        <div>
          <label className="label" htmlFor="proposal-note">
            Nota per «Rimanda in approvazione» (facoltativa)
          </label>
          <textarea id="proposal-note" className="input min-h-[72px]" maxLength={500} value={note} onChange={(event) => setNote(event.target.value)} />
          <div className="mt-1 text-xs text-mc-text-3">{note.length} / 500 caratteri</div>
        </div>
      )}
      <ActionBar item={selected.raw} kind={selected.kind} note={note} onRun={runAction} />
      <section>
        <h4 className="mb-2 text-sm font-medium text-mc-text">Cronologia</h4>
        <Timeline events={proposalAuditEvents(selected.raw)} />
      </section>
    </div>
  ) : null

  return (
    <Shell title="Proposte">
      <ToastRegion toasts={toast ? [{ id: 'proposals', ...toast }] : []} onDismiss={() => setToast(null)} />
      <Tabs
        label="Sorgente delle proposte"
        tabs={SOURCE_TABS}
        active={source}
        onChange={(id) => {
          setSource(id as SourceTab)
          setSelectedKey(null)
          setNextStep(null)
        }}
        panelId="proposals-panel"
      />

      <div id="proposals-panel" role="tabpanel" aria-labelledby={`tab-${source}`} tabIndex={0} className="mt-4">
        {nextStep && (
          <div role="status" className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-mc-border-strong bg-mc-surface-2 px-3 py-2 text-sm">
            <span>Fase successiva:</span>
            <Link href={nextStep.href} className="link-touch font-medium">{nextStep.label} →</Link>
            <span className="text-xs text-mc-text-3">{nextStep.hint}</span>
            <button type="button" className="btn-ghost ml-auto" onClick={() => setNextStep(null)}>Chiudi</button>
          </div>
        )}
        <FilterBar
          chips={PROPOSAL_BUCKETS.map((bucket) => ({ id: bucket.id, label: bucket.label, count: counts[bucket.id] }))}
          active={buckets}
          onChange={(next) => setBuckets(next as ProposalBucket[])}
          onReset={() => {
            setBuckets([])
            setArchiveOnly(false)
            setQuery('')
            setAppliedQuery('')
            updateUrlQuery('')
          }}
          resultCount={filtered.length}
          dirty={buckets.length > 0 || archiveOnly || Boolean(appliedQuery)}
          label="Filtra proposte"
        >
          <div className="flex flex-wrap items-end gap-2">
            <form
              role="search"
              className="flex min-w-0 flex-1 items-end gap-2"
              onSubmit={(event) => {
                event.preventDefault()
                const value = query.trim()
                setAppliedQuery(value)
                updateUrlQuery(value)
              }}
            >
              <div className="min-w-0 flex-1">
                <label className="label" htmlFor="proposals-search">
                  Cerca proposte
                </label>
                <input
                  id="proposals-search"
                  className="input"
                  type="search"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="Titolo, canale, piattaforma…"
                />
              </div>
              <Button type="submit" variant="secondary">
                Cerca
              </Button>
            </form>
            <button type="button" className="chip" aria-pressed={archiveOnly} onClick={() => setArchiveOnly((value) => !value)}>
              Archivio
            </button>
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

        {source === 'youtube' && youtubePendingAudit.length > 0 && (
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <SafeAction
              label={`Approva tutte (${youtubePendingAudit.length})`}
              confirmTitle="Approva tutte le proposte YouTube?"
              confirmLabel="Approva tutte"
              variant="primary"
              preview={
                <div className="space-y-2">
                  <p>Verranno approvate <strong>{youtubePendingAudit.length}</strong> proposte YouTube (audit) ancora in attesa.</p>
                  <ul className="max-h-40 space-y-1 overflow-auto text-xs">
                    {youtubePendingAudit.slice(0, 8).map((item) => (
                      <li key={item.key} className="truncate" title={item.title}>• {item.title}</li>
                    ))}
                    {youtubePendingAudit.length > 8 && <li className="text-mc-text-3">…e altre {youtubePendingAudit.length - 8}</li>}
                  </ul>
                  <p className="text-xs text-mc-text-3">Le proposte diventano approvate e pronte per la pubblicazione.</p>
                </div>
              }
              onRun={() => bulkRun('apply')}
            />
            <SafeAction
              label={`Scarta tutte (${youtubePendingAudit.length})`}
              confirmTitle="Scartare tutte le proposte YouTube?"
              confirmLabel="Scarta tutte"
              variant="secondary"
              preview={
                <div className="space-y-2">
                  <p>Verranno scartate <strong>{youtubePendingAudit.length}</strong> proposte YouTube (audit) ancora in attesa.</p>
                  <ul className="max-h-40 space-y-1 overflow-auto text-xs">
                    {youtubePendingAudit.slice(0, 8).map((item) => (
                      <li key={item.key} className="truncate" title={item.title}>• {item.title}</li>
                    ))}
                    {youtubePendingAudit.length > 8 && <li className="text-mc-text-3">…e altre {youtubePendingAudit.length - 8}</li>}
                  </ul>
                  <p className="text-xs text-mc-text-3">Le proposte scartate vengono archiviate come ignorate.</p>
                </div>
              }
              onRun={() => bulkRun('ignore')}
            />
            {bulkError && <span className="text-xs text-mc-bad">{bulkError}</span>}
          </div>
        )}

        {err && <ErrorBanner error={err} onRetry={() => (errFromMore ? void loadMore() : void load())} />}
        {loading && <SkeletonList rows={4} />}
        {!loading && !err && items.length === 0 && (
          appliedQuery ? (
            <EmptyState
              title="Nessuna proposta trovata"
              description={`Nessuna proposta corrisponde a «${appliedQuery}». Prova un’altra parola o azzera i filtri.`}
            />
          ) : (
            <EmptyState title="Nessuna proposta" description="Non ci sono proposte per questa sorgente." />
          )
        )}
        {!loading && items.length > 0 && filtered.length === 0 && (
          <EmptyState title="Nessun risultato" description={archiveOnly ? 'Nessuna proposta archiviata con questi filtri.' : 'Prova ad attivare Archivio o ad azzerare i filtri.'} />
        )}

        <div className="space-y-2">
          {filtered.map((proposal) => (
            <ProposalRow
              key={proposal.key}
              proposal={{
                id: proposal.key,
                title: proposal.title,
                type: proposal.typeLabel,
                channel: proposal.channel,
                platform: proposal.platform,
                status: proposal.status,
                date: proposal.date,
                archived: proposal.archived,
              }}
              selected={proposal.key === selectedKey}
              onOpen={setSelectedKey}
              onMenu={setSelectedKey}
            />
          ))}
        </div>

        <p aria-live="polite" className="sr-only">
          {loadingMore
            ? 'Caricamento altre proposte…'
            : hasMore
              ? `${items.length} proposte caricate, altre disponibili`
              : items.length > 0
                ? 'Tutte le proposte sono state caricate'
                : ''}
        </p>

        {!loading && hasMore && (
          <div className="mt-4">
            <Button variant="secondary" className="w-full" loading={loadingMore} loadingLabel="Caricamento…" onClick={() => void loadMore()}>
              Carica altri
            </Button>
          </div>
        )}
        {!loading && !loadingMore && !hasMore && items.length > 0 && (
          <p className="mt-4 text-center text-xs text-mc-text-3">Fine lista.</p>
        )}
      </div>

      <Drawer open={Boolean(selected)} onClose={() => setSelectedKey(null)} title={selected?.title || 'Dettaglio proposta'} side="right" widthClass="w-full max-w-xl">
        {detail}
      </Drawer>
    </Shell>
  )
}
