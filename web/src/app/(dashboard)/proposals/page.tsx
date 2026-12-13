'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ActionBar, type ProposalAction } from '@/components/ActionBar'
import { PlatformStatusList } from '@/components/PlatformStatusList'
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
import type { SafeActionResult } from '@/components/SafeAction'
import { isCurrentToken, nextToken, type RequestToken } from '@/lib/async-guard'
import { humanError } from '@/lib/errors'
import {
  PROPOSAL_BUCKETS,
  filterProposals,
  normalizeProposals,
  proposalAuditEvents,
  proposalBucketCounts,
  sortProposals,
  type NormalizedProposal,
  type ProposalBucket,
  type ProposalSource,
} from '@/lib/proposals-model'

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

type FetchSpec = { url: string; source: ProposalSource; typeLabel: string; ytType?: string }

export default function ProposalsPage() {
  const [source, setSource] = useState<SourceTab>('all')
  const [items, setItems] = useState<NormalizedProposal[]>([])
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState('')
  const [buckets, setBuckets] = useState<ProposalBucket[]>([])
  const [archiveOnly, setArchiveOnly] = useState(false)
  const [query, setQuery] = useState('')
  const [appliedQuery, setAppliedQuery] = useState('')
  const [selectedKey, setSelectedKey] = useState<string | null>(null)
  const [note, setNote] = useState('')
  const [toast, setToast] = useState<Omit<ToastItem, 'id'> | null>(null)
  const listToken = useRef<RequestToken>({ current: 0 })

  const load = useCallback(async () => {
    const token = nextToken(listToken.current)
    setLoading(true)
    setErr('')
    const specs: FetchSpec[] = []
    if (source === 'all' || source === 'social') specs.push({ url: '/api/gui/social/proposals', source: 'social', typeLabel: 'Social' })
    if (source === 'all' || source === 'youtube') {
      for (const type of ['audit', 'schedule', 'playlist']) {
        specs.push({ url: `/api/gui/youtube/proposals?type=${type}`, source: 'youtube', typeLabel: `YouTube ${type}`, ytType: type })
      }
    }
    if (source === 'all' || source === 'mail') specs.push({ url: '/api/gui/mail/pending', source: 'mail', typeLabel: 'Mail' })
    if (source === 'all' || source === 'music') specs.push({ url: '/api/gui/music/ideas?limit=200', source: 'music', typeLabel: 'Musica' })

    const results = await Promise.all(specs.map(async (spec) => ({ spec, json: await jget(spec.url) })))
    // Ignora il risultato se nel frattempo è partita una richiesta più recente (tab o filtri cambiati).
    if (!isCurrentToken(listToken.current, token)) return
    const collected: NormalizedProposal[] = []
    const errors: string[] = []
    for (const { spec, json } of results) {
      if (json.ok) collected.push(...normalizeProposals(spec.source, json.data, { typeLabel: spec.typeLabel, ytType: spec.ytType }))
      else errors.push(`${spec.typeLabel}: ${humanError(json.error).message}`)
    }
    setItems(sortProposals(collected))
    if (errors.length > 0) setErr(errors.join(' '))
    setLoading(false)
  }, [source])

  useEffect(() => {
    void load()
  }, [load])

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
  const counts = useMemo(() => proposalBucketCounts(items, { archiveOnly, query: appliedQuery }), [items, archiveOnly, appliedQuery])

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
    await load()
    return { ok: true }
  }

  const detail = selected ? (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="min-w-0 break-words font-medium text-mc-text">{selected.title}</h3>
        <StatusBadge status={selected.status} />
        <PlatformBadge platform={selected.platform} />
      </div>
      <div className="text-xs text-mc-text-3">
        {[selected.typeLabel, selected.channel, selected.date].filter(Boolean).join(' · ')}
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
        }}
        panelId="proposals-panel"
      />

      <div id="proposals-panel" role="tabpanel" aria-labelledby={`tab-${source}`} tabIndex={0} className="mt-4">
        <FilterBar
          chips={PROPOSAL_BUCKETS.map((bucket) => ({ id: bucket.id, label: bucket.label, count: counts[bucket.id] }))}
          active={buckets}
          onChange={(next) => setBuckets(next as ProposalBucket[])}
          onReset={() => {
            setBuckets([])
            setArchiveOnly(false)
            setQuery('')
            setAppliedQuery('')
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
                setAppliedQuery(query.trim())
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

        {err && <ErrorBanner error={err} onRetry={load} />}
        {loading && <SkeletonList rows={4} />}
        {!loading && !err && items.length === 0 && (
          <EmptyState title="Nessuna proposta" description="Non ci sono proposte per questa sorgente." />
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
      </div>

      <Drawer open={Boolean(selected)} onClose={() => setSelectedKey(null)} title={selected?.title || 'Dettaglio proposta'} side="right" widthClass="w-full max-w-xl">
        {detail}
      </Drawer>
    </Shell>
  )
}
