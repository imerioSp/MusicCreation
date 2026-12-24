'use client'
import { useEffect, useRef, useState } from 'react'
import { isCurrentToken, nextToken, type RequestToken } from '@/lib/async-guard'
import Link from 'next/link'
import { ActionBar, type ProposalAction } from '@/components/ActionBar'
import { PlatformStatusList } from '@/components/PlatformStatusList'
import { Shell } from '@/components/Shell'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'
import { StatusBadge } from '@/components/StatusBadge'
import { Drawer } from '@/components/ui/Drawer'
import { KpiCard } from '@/components/ui/KpiCard'
import { ToastRegion, type ToastItem } from '@/components/ui/Toast'
import type { SafeActionResult } from '@/components/SafeAction'
import { humanError } from '@/lib/errors'
import type { ProposalKind } from '@/lib/actions'
import { itemPreview, itemSource, itemTitle, itemWhen } from '@/lib/preview'
import { CHANNELS, normalizeVideoStats, type VideoStats } from '@/lib/video-model'

// «Reply pending» non è qui: è la stessa coda gestita in Commenti (e dal job di invio).
type CardKey = 'mails' | 'unsubs' | 'yt_audit' | 'yt_schedule' | 'yt_playlist' | 'social'
type CardDef = { key: CardKey; label: string; pendingKey: string; kind: 'mail' | 'unsub' | 'yt' | 'social'; ytType?: 'audit' | 'schedule' | 'playlist' }

const CARDS: CardDef[] = [
  { key: 'mails', label: 'Mail in attesa', pendingKey: 'mails', kind: 'mail' },
  { key: 'unsubs', label: 'Disiscrizioni in attesa', pendingKey: 'unsubs', kind: 'unsub' },
  { key: 'yt_audit', label: 'Proposte YouTube', pendingKey: 'yt_proposals', kind: 'yt', ytType: 'audit' },
  { key: 'yt_schedule', label: 'Programmazione YouTube', pendingKey: 'yt_schedule', kind: 'yt', ytType: 'schedule' },
  { key: 'yt_playlist', label: 'Playlist YouTube', pendingKey: 'yt_playlist', kind: 'yt', ytType: 'playlist' },
  { key: 'social', label: 'Proposte social', pendingKey: 'social', kind: 'social' },
]

function proposalKind(card: CardDef): ProposalKind {
  return card.kind === 'yt' ? 'youtube' : card.kind
}

async function jget(url: string) {
  const r = await fetch(url).catch(() => null)
  if (!r) return { ok: false, error: 'upstream_unreachable' }
  return r.json().catch(() => ({ ok: false, error: 'invalid_json' }))
}
async function jpost(url: string, body?: unknown) {
  const init: RequestInit = { method: 'POST' }
  if (body !== undefined) { init.headers = { 'Content-Type': 'application/json' }; init.body = JSON.stringify(body) }
  const r = await fetch(url, init)
  return r.json().catch(() => ({ ok: false, error: 'invalid_json' }))
}

export default function DashboardPage() {
  const [data, setData] = useState<any>(null)
  const [err, setErr] = useState('')
  const [selected, setSelected] = useState<CardKey | null>(null)
  const [items, setItems] = useState<any[]>([])
  const [loadingItems, setLoadingItems] = useState(false)
  const [listErr, setListErr] = useState('')
  const [toast, setToast] = useState<Omit<ToastItem, 'id'> | null>(null)
  const [videoStats, setVideoStats] = useState<VideoStats | null>(null)
  const [videoErr, setVideoErr] = useState('')
  // Una sola coda alla volta: le risposte di una card aperta prima vengono scartate.
  const queueToken = useRef<RequestToken>({ current: 0 })

  async function loadDashboard() {
    setErr('')
    const j = await jget('/api/gui/dashboard')
    if (j.ok) setData(j.data); else setErr(j.error || 'Errore')
  }
  async function loadVideoStats() {
    const j = await jget('/api/gui/videos/stats')
    if (j.ok) { setVideoStats(normalizeVideoStats(j.data)); setVideoErr('') }
    else { setVideoStats(null); setVideoErr(j.error || 'Errore') }
  }
  useEffect(() => { loadDashboard(); loadVideoStats() }, [])
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(null), 4000); return () => clearTimeout(t) }, [toast])

  const selectedCard = CARDS.find((c) => c.key === selected) || null

  async function loadItems(key: CardKey) {
    const card = CARDS.find((c) => c.key === key); if (!card) return
    const token = nextToken(queueToken.current)
    setLoadingItems(true); setListErr('')
    let j: any
    if (card.kind === 'mail' || card.kind === 'unsub') j = await jget('/api/gui/mail/pending')
    else if (card.kind === 'social') j = await jget('/api/gui/social/proposals')
    else j = await jget('/api/gui/youtube/proposals?type=' + (card.ytType || 'audit'))
    // Una card aperta dopo ha già la sua richiesta: questa risposta è vecchia.
    if (!isCurrentToken(queueToken.current, token)) return
    if (!j.ok) {
      setListErr(j.error || 'Errore caricamento'); setItems([])
    } else if (card.kind === 'mail' || card.kind === 'unsub') {
      const map: any = { mails: j.data?.mails || [], unsubs: j.data?.unsubs || [] }
      setItems(map[key] || [])
    } else {
      setItems(j.data?.items || [])
    }
    setLoadingItems(false)
  }

  function openDrawer(key: CardKey) {
    setSelected(key)
    setItems([])
    setListErr('')
    void loadItems(key)
  }
  function closeDrawer() {
    // Invalida la richiesta in corso: se arriva dopo la chiusura viene scartata.
    nextToken(queueToken.current)
    setSelected(null)
    setItems([])
    setListErr('')
  }

  async function runAction(item: any, action: ProposalAction, platforms?: string[]): Promise<SafeActionResult> {
    if (!selectedCard) return { ok: false, error: 'no_card' }
    let base = ''
    if (selectedCard.kind === 'mail' || selectedCard.kind === 'unsub') {
      base = '/api/gui/mail/' + (selectedCard.kind === 'mail' ? 'mail' : 'unsub') + '/' + encodeURIComponent(item.id)
    } else if (selectedCard.kind === 'social') {
      base = '/api/gui/social/proposals/' + encodeURIComponent(item.id)
    } else if (selectedCard.kind === 'yt') {
      base = '/api/gui/youtube/proposals/' + encodeURIComponent(item.id) + '?type=' + (selectedCard.ytType || 'audit')
    } else {
      return { ok: false, error: 'unsupported' }
    }
    let actionPath: string = action
    if (action === 'approve') actionPath = selectedCard.kind === 'mail' || selectedCard.kind === 'unsub' ? 'approve' : 'apply'
    if (action === 'ignore') actionPath = selectedCard.kind === 'mail' || selectedCard.kind === 'unsub' ? 'discard' : 'ignore'
    if ((action === 'retry' || action === 'reapprove') && selectedCard.kind !== 'social' && selectedCard.kind !== 'yt') {
      return { ok: false, error: 'unsupported' }
    }
    const body = action === 'retry' ? { platforms: platforms || [] } : undefined
    const j = await jpost(base + '/' + actionPath, body)
    if (!j.ok) return { ok: false, error: j.error || 'Azione non riuscita' }
    await loadItems(selectedCard.key)
    await loadDashboard()
    return { ok: true }
  }

  const p = data?.pending || {}

  function renderItem(it: any) {
    if (!selectedCard) return null
    const title = itemTitle(it)
    const meta = [it.id ? String(it.id) : '', itemSource(it), itemWhen(it)].filter(Boolean).join(' · ')
    const text = itemPreview(it)
    return (
      <div key={String(it.id || title)} className="border-b border-mc-border py-3 last:border-0">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="break-words text-sm font-medium">{title}</div>
            {meta && <div className="mt-1 break-words text-xs text-mc-text-3">{meta}</div>}
          </div>
          <StatusBadge status={it.status} />
        </div>
        {text && <p className="mt-1 line-clamp-2 whitespace-pre-wrap text-xs text-mc-text-3">{text}</p>}
        <PlatformStatusList item={it} />
        <div className="mt-2">
          <ActionBar
            item={it}
            kind={proposalKind(selectedCard)}
            onRun={(action) => runAction(it, action)}
            onDone={(result) => {
              if (result.ok) setToast({ tone: 'success', message: 'Azione completata.' })
              else setToast({ tone: 'error', message: humanError(result.error).message })
            }}
          />
        </div>
      </div>
    )
  }

  return (
    <Shell title="Dashboard">
      <ToastRegion
        toasts={toast ? [{ id: 'dashboard', ...toast }] : []}
        onDismiss={() => setToast(null)}
      />
      {err && <ErrorBanner error={err} onRetry={() => void loadDashboard()} />}

      <p role="status" className="sr-only">
        {data ? 'Dati della dashboard aggiornati.' : err ? 'Dati della dashboard non disponibili.' : 'Caricamento dati della dashboard…'}
      </p>
      <div className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-4">
        {CARDS.map((c) => {
          const count = (p as any)[c.pendingKey]
          return (
            <KpiCard
              key={c.key}
              label={c.label}
              value={count ?? null}
              loading={!data && !err}
              tone={typeof count === 'number' && count > 0 ? 'warn' : 'neutral'}
              onClick={() => openDrawer(c.key)}
            />
          )
        })}
      </div>

      <div className="card mb-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-medium">Video (Notion)</h2>
          <Link href="/videos" className="link-touch text-sm">Apri elenco</Link>
        </div>
        {videoErr ? (
          videoErr === 'notion_not_configured' ? (
            <div className="mt-2">
              <EmptyState title="Notion non configurato" description="Aggiungi NOTION_TOKEN e NOTION_DATABASE_ID nelle variabili d’ambiente del server per vedere i contatori." />
            </div>
          ) : (
            <div className="mt-2">
              <ErrorBanner error={videoErr} onRetry={() => void loadVideoStats()} />
            </div>
          )
        ) : !videoStats ? (
          <div className="mt-2">
            <SkeletonList rows={1} label="Caricamento contatori video…" />
          </div>
        ) : (
          <>
            <div className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-4">
              <div><div className="text-xs text-mc-text-3">Totale video</div><div className="text-2xl font-semibold">{videoStats.total}</div></div>
              {CHANNELS.map((c) => (
                <div key={c.slug}><div className="text-xs text-mc-text-3">{c.label}</div><div className="text-2xl font-semibold">{videoStats.byChannel[c.slug] ?? 0}</div></div>
              ))}
              <div><div className="text-xs text-mc-text-3">Pubblicati</div><div className="text-2xl font-semibold">{videoStats.byPublicationStatus['Pubblicato'] ?? 0}</div></div>
            </div>
            {Object.keys(videoStats.byPublicationStatus).length > 0 && (
              <div className="mt-3 flex flex-wrap gap-2 text-xs">
                {Object.entries(videoStats.byPublicationStatus).map(([status, count]) => (
                  <span key={status} className="badge badge-neutral">{status}: {count}</span>
                ))}
              </div>
            )}
            {videoStats.truncated && <p className="mt-2 text-xs text-mc-text-3">Contatori calcolati sui video più recenti.</p>}
          </>
        )}
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <div className="card">
          <h2 className="mb-3 font-medium">Ultimi lavori</h2>
          <div className="space-y-2 text-sm">
            {(data?.runs || []).map((run: any) => (
              <div key={run.id} className="flex flex-wrap items-center justify-between gap-2 border-b border-mc-border pb-2 last:border-0">
                <span className="min-w-0 truncate">{run.name}</span>
                <StatusBadge status={run.conclusion || run.status} />
              </div>
            ))}
            {!data && <div className="text-mc-text-2">{err ? 'Dati non disponibili.' : 'Caricamento…'}</div>}
            {data && (data?.runs || []).length === 0 && <EmptyState>Nessun lavoro recente.</EmptyState>}
          </div>
        </div>
        <div className="card">
          <h2 className="mb-3 font-medium">Ultime idee/brani</h2>
          <div className="space-y-2 text-sm">
            {(data?.recent || []).map((item: any) => (
              <div key={item.id || item.title} className="flex flex-wrap items-center justify-between gap-2 border-b border-mc-border pb-2 last:border-0">
                <span className="min-w-0 truncate">{item.title || item.id}</span>
                <StatusBadge status={item.status} />
              </div>
            ))}
            {!data && <div className="text-mc-text-2">{err ? 'Dati non disponibili.' : 'Caricamento…'}</div>}
            {data && (data?.recent || []).length === 0 && <EmptyState>Nessuna idea o brano recente.</EmptyState>}
          </div>
        </div>
      </div>

      {selected && selectedCard && (
        <Drawer open onClose={closeDrawer} title={`Coda: ${selectedCard.label}`} side="right" widthClass="w-full max-w-xl">
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <span className="text-xs text-mc-text-3">
              Elementi in attesa: <span className="rounded-full bg-mc-surface-3 px-2 py-0.5 text-mc-text">{(p as any)[selectedCard.pendingKey] ?? 'non disponibile'}</span>
            </span>
            <button type="button" className="btn-secondary ml-auto" onClick={() => loadItems(selectedCard.key)}>
              Aggiorna
            </button>
          </div>
          <div className="flex-1">
            {listErr && <ErrorBanner error={listErr} onRetry={() => loadItems(selectedCard.key)} />}
            {loadingItems && <SkeletonList />}
            {!loadingItems && !listErr && items.length === 0 && <EmptyState>Nessun elemento in coda.</EmptyState>}
            {!loadingItems && !listErr && items.length > 0 && <div>{items.map(renderItem)}</div>}
          </div>
        </Drawer>
      )}
    </Shell>
  )
}
