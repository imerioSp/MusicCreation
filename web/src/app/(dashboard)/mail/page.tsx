'use client'
import { useEffect, useState } from 'react'
import { ActionBar, type ProposalAction } from '@/components/ActionBar'
import { Shell } from '@/components/Shell'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'
import { StatusBadge } from '@/components/StatusBadge'
import { ToastRegion, type ToastItem } from '@/components/ui/Toast'
import { itemPreview, itemSource, itemTitle, itemWhen } from '@/lib/preview'
import { humanError } from '@/lib/errors'
import type { SafeActionResult } from '@/components/SafeAction'
import type { ProposalKind } from '@/lib/actions'

function MailSection({ title, kind, items, onRun, onDone }: { title: string; kind: ProposalKind; items: any[]; onRun: (item: any, action: ProposalAction, platforms?: string[]) => Promise<SafeActionResult>; onDone: (r: SafeActionResult) => void }) {
  const pending = (items || []).filter((x: any) => (x.status || 'pending') === 'pending')
  return (
    <section className="card">
      <h2 className="mb-3 font-medium">{title}</h2>
      {pending.length === 0 && <p className="text-sm text-slate-400">Nessun elemento pending.</p>}
      <div className="space-y-3">
        {pending.map((it: any) => (
          <div key={it.id} className="border-b border-slate-800 pb-3 last:border-0 last:pb-0">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="break-words font-medium">{itemTitle(it)}</div>
                <div className="text-xs text-slate-400">{[itemSource(it), itemWhen(it)].filter(Boolean).join(' · ') || 'dettagli non disponibili'}</div>
              </div>
              <StatusBadge status={it.status} />
            </div>
            {itemPreview(it) && <p className="mt-1 line-clamp-2 whitespace-pre-wrap text-xs text-slate-400">{itemPreview(it)}</p>}
            <div className="mt-2">
              <ActionBar item={it} kind={kind} onRun={(action, platforms) => onRun(it, action, platforms)} onDone={onDone} />
            </div>
          </div>
        ))}
      </div>
    </section>
  )
}

export default function MailPage() {
  const [data, setData] = useState<any>(null)
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(true)
  const [toast, setToast] = useState<Omit<ToastItem, 'id'> | null>(null)

  async function load() {
    setLoading(true); setErr('')
    const j = await fetch('/api/gui/mail/pending').then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) setData(j.data)
    else setErr(j.error || 'Errore')
    setLoading(false)
  }
  useEffect(() => { load() }, [])
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(null), 4000); return () => clearTimeout(t) }, [toast])

  async function act(kind: ProposalKind, item: any, action: ProposalAction): Promise<SafeActionResult> {
    if (action !== 'approve' && action !== 'ignore') return { ok: false, error: 'unsupported' }
    const k = kind === 'unsub' ? 'unsub' : 'mail'
    const a = action === 'approve' ? 'approve' : 'discard'
    const j = await fetch(`/api/gui/mail/${k}/${encodeURIComponent(item.id)}/${a}`, { method: 'POST' }).then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) { setToast({ tone: 'success', message: action === 'approve' ? 'Elemento approvato.' : 'Elemento rifiutato.' }); await load(); return { ok: true } }
    return { ok: false, error: j.error || 'Errore' }
  }

  return (
    <Shell title="Mail / Pending">
      <ToastRegion toasts={toast ? [{ id: 'mail', ...toast }] : []} onDismiss={() => setToast(null)} />
      {err && <ErrorBanner error={err} onRetry={load} />}
      {loading && <SkeletonList />}
      {!loading && data && (
        <div className="space-y-4">
          <MailSection title="Mail pending" kind="mail" items={data?.mails || []} onRun={(item, a) => act('mail', item, a)} onDone={(result) => { if (!result.ok) setToast({ tone: 'error', message: humanError(result.error).message }) }} />
          <MailSection title="Unsubscribe pending" kind="unsub" items={data?.unsubs || []} onRun={(item, a) => act('unsub', item, a)} onDone={(result) => { if (!result.ok) setToast({ tone: 'error', message: humanError(result.error).message }) }} />
          <section className="card">
            <h2 className="mb-3 font-medium">Reply pending (solo lettura)</h2>
            <div className="space-y-3">
              {(data?.replies || []).slice(0, 50).map((r: any) => (
                <div key={r.id} className="border-b border-slate-800 pb-3 last:border-0 last:pb-0">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="break-words font-medium">{itemTitle(r)}</div>
                      <div className="text-xs text-slate-400">{[itemSource(r), itemWhen(r)].filter(Boolean).join(' · ') || 'dettagli non disponibili'}</div>
                    </div>
                    <StatusBadge status={r.status} />
                  </div>
                  {itemPreview(r) && <p className="mt-1 line-clamp-2 whitespace-pre-wrap text-xs text-slate-400">{itemPreview(r)}</p>}
                  <p className="mt-1 text-xs text-slate-400">Nessuna azione disponibile.</p>
                </div>
              ))}
              {(data?.replies || []).length === 0 && <EmptyState>Nessuna risposta pending.</EmptyState>}
            </div>
          </section>
        </div>
      )}
    </Shell>
  )
}
