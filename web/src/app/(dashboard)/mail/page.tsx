'use client'
import { useEffect, useState } from 'react'
import Link from 'next/link'
import { useSearchParams } from 'next/navigation'
import { ActionBar, type ProposalAction } from '@/components/ActionBar'
import { Shell } from '@/components/Shell'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'
import { StatusBadge } from '@/components/StatusBadge'
import { ToastRegion, type ToastItem } from '@/components/ui/Toast'
import { itemPreview, itemSource, itemTitle, itemWhen } from '@/lib/preview'
import { humanError } from '@/lib/errors'
import { readSearchQuery } from '@/lib/global-search'
import type { SafeActionResult } from '@/components/SafeAction'
import type { ProposalKind } from '@/lib/actions'

/** Blocco di elementi mostrati prima di «Carica altri». */
const PAGE_SIZE = 20

/** La posta pending non ha un cursor nel backend: il filtro è locale. */
function matchesQuery(item: any, needle: string): boolean {
  if (!needle) return true
  return [itemTitle(item), itemSource(item), itemWhen(item), itemPreview(item), item?.status]
    .filter(Boolean)
    .join(' ')
    .toLowerCase()
    .includes(needle)
}

function ShowMore({ shown, total, onMore }: { shown: number; total: number; onMore: () => void }) {
  if (shown >= total) return null
  return (
    <button type="button" className="btn-secondary mt-2 w-full" onClick={onMore}>
      Carica altri ({total - shown} rimasti)
    </button>
  )
}

function MailSection({
  title,
  kind,
  items,
  query,
  onRun,
  onDone,
}: {
  title: string
  kind: ProposalKind
  items: any[]
  query: string
  onRun: (item: any, action: ProposalAction, platforms?: string[]) => Promise<SafeActionResult>
  onDone: (r: SafeActionResult) => void
}) {
  const [visible, setVisible] = useState(PAGE_SIZE)
  const pending = (items || []).filter((x: any) => (x.status || 'pending') === 'pending').filter((x: any) => matchesQuery(x, query))
  useEffect(() => setVisible(PAGE_SIZE), [query, items.length])
  const shown = pending.slice(0, visible)
  return (
    <section className="card">
      <h2 className="mb-3 font-medium">{title}</h2>
      {pending.length === 0 && <p className="text-sm text-mc-text-3">{query ? 'Nessun elemento corrisponde alla ricerca.' : 'Nessun elemento in attesa.'}</p>}
      <div className="space-y-3">
        {shown.map((it: any) => (
          <div key={it.id} className="border-b border-mc-border pb-3 last:border-0 last:pb-0">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="break-words font-medium">{itemTitle(it)}</div>
                <div className="text-xs text-mc-text-3">{[itemSource(it), itemWhen(it)].filter(Boolean).join(' · ') || 'dettagli non disponibili'}</div>
              </div>
              <StatusBadge status={it.status} />
            </div>
            {itemPreview(it) && <p className="mt-1 line-clamp-2 whitespace-pre-wrap text-xs text-mc-text-3">{itemPreview(it)}</p>}
            <div className="mt-2">
              <ActionBar item={it} kind={kind} onRun={(action, platforms) => onRun(it, action, platforms)} onDone={onDone} />
            </div>
          </div>
        ))}
      </div>
      <ShowMore shown={shown.length} total={pending.length} onMore={() => setVisible((value) => value + PAGE_SIZE)} />
    </section>
  )
}

export default function MailPage() {
  const searchParams = useSearchParams()
  const query = readSearchQuery(searchParams.toString()).toLowerCase()
  const [data, setData] = useState<any>(null)
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(true)
  const [toast, setToast] = useState<Omit<ToastItem, 'id'> | null>(null)
  const [repliesVisible, setRepliesVisible] = useState(PAGE_SIZE)

  async function load() {
    setLoading(true); setErr('')
    const j = await fetch('/api/gui/mail/pending').then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) setData(j.data)
    else setErr(j.error || 'Errore')
    setLoading(false)
  }
  useEffect(() => { load() }, [])
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(null), 4000); return () => clearTimeout(t) }, [toast])
  useEffect(() => { setRepliesVisible(PAGE_SIZE) }, [query, data?.replies?.length])

  async function act(kind: ProposalKind, item: any, action: ProposalAction): Promise<SafeActionResult> {
    if (action !== 'approve' && action !== 'ignore') return { ok: false, error: 'unsupported' }
    const k = kind === 'unsub' ? 'unsub' : 'mail'
    const a = action === 'approve' ? 'approve' : 'discard'
    const j = await fetch(`/api/gui/mail/${k}/${encodeURIComponent(item.id)}/${a}`, { method: 'POST' }).then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) { setToast({ tone: 'success', message: action === 'approve' ? 'Elemento approvato.' : 'Elemento ignorato.' }); await load(); return { ok: true } }
    return { ok: false, error: j.error || 'Errore' }
  }

  const replies: any[] = (data?.replies || []).filter((r: any) => matchesQuery(r, query))

  return (
    <Shell title="Mail in attesa">
      <ToastRegion toasts={toast ? [{ id: 'mail', ...toast }] : []} onDismiss={() => setToast(null)} />
      {err && <ErrorBanner error={err} onRetry={load} />}
      {loading && <SkeletonList />}
      {!loading && data && (
        <div className="space-y-4">
          <MailSection title="Mail in attesa" kind="mail" items={data?.mails || []} query={query} onRun={(item, a) => act('mail', item, a)} onDone={(result) => { if (!result.ok) setToast({ tone: 'error', message: humanError(result.error).message }) }} />
          <MailSection title="Disiscrizioni in attesa" kind="unsub" items={data?.unsubs || []} query={query} onRun={(item, a) => act('unsub', item, a)} onDone={(result) => { if (!result.ok) setToast({ tone: 'error', message: humanError(result.error).message }) }} />
          <section className="card">
            <h2 className="mb-1 font-medium">Risposte in attesa (solo lettura)</h2>
            <p className="mb-3 text-xs text-mc-text-3">
              È la stessa coda che gestisci in <Link href="/comments" className="link-touch underline underline-offset-2">Commenti</Link>: qui è solo in lettura, l’invio lo fa il job automatico.
            </p>
            <div className="space-y-3">
              {replies.slice(0, repliesVisible).map((r: any) => (
                <div key={r.id} className="border-b border-mc-border pb-3 last:border-0 last:pb-0">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="break-words font-medium">{itemTitle(r)}</div>
                      <div className="text-xs text-mc-text-3">{[itemSource(r), itemWhen(r)].filter(Boolean).join(' · ') || 'dettagli non disponibili'}</div>
                    </div>
                    <StatusBadge status={r.status} />
                  </div>
                  {itemPreview(r) && <p className="mt-1 line-clamp-2 whitespace-pre-wrap text-xs text-mc-text-3">{itemPreview(r)}</p>}
                  <p className="mt-1 text-xs text-mc-text-3">Nessuna azione disponibile.</p>
                </div>
              ))}
              {replies.length === 0 && <EmptyState>{query ? 'Nessuna risposta corrisponde alla ricerca.' : 'Nessuna risposta in attesa.'}</EmptyState>}
            </div>
            <ShowMore shown={Math.min(repliesVisible, replies.length)} total={replies.length} onMore={() => setRepliesVisible((value) => value + PAGE_SIZE)} />
          </section>
        </div>
      )}
    </Shell>
  )
}
