'use client'
import { useEffect, useState } from 'react'
import { ActionBar } from '@/components/ActionBar'
import { Shell } from '@/components/Shell'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'
import { StatusBadge } from '@/components/StatusBadge'
import { PlatformStatusList } from '@/components/PlatformStatusList'
import { itemSource, itemTitle, itemWhen } from '@/lib/preview'
import type { SafeActionResult } from '@/components/SafeAction'

export default function SocialPage() {
  const [items, setItems] = useState<any[]>([])
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(true)
  const [toast, setToast] = useState('')

  async function load() {
    setLoading(true); setErr('')
    const j = await fetch('/api/gui/social/proposals').then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) setItems(j.data?.items || [])
    else setErr(j.error || 'Errore')
    setLoading(false)
  }
  useEffect(() => { load() }, [])
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(''), 4000); return () => clearTimeout(t) }, [toast])

  async function act(id: string, action: 'approve' | 'ignore'): Promise<SafeActionResult> {
    const j = await fetch(`/api/gui/social/proposals/${encodeURIComponent(id)}/${action === 'approve' ? 'apply' : 'ignore'}`, { method: 'POST' }).then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) { setToast(action === 'approve' ? 'Proposta approvata.' : 'Proposta ignorata.'); await load(); return { ok: true } }
    return { ok: false, error: j.error || 'Errore' }
  }

  return (
    <Shell title="Social (SocialBot)">
      <div aria-live="polite" className="sr-only">{toast}</div>
      {err && <ErrorBanner error={err} onRetry={load} />}
      {loading && <SkeletonList />}
      {!loading && !err && items.length === 0 && <EmptyState>Nessuna proposta social in coda.</EmptyState>}
      <div className="space-y-3">
        {items.map((it: any) => (
          <article key={it.id} className="card">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0">
                <h2 className="break-words font-medium">{itemTitle(it)}</h2>
                <div className="mt-1 text-xs text-slate-400">
                  {itemSource(it) && <span>{itemSource(it)} · </span>}
                  {itemWhen(it) || 'data non disponibile'}
                </div>
              </div>
              <StatusBadge status={it.status} />
            </div>
            <PlatformStatusList item={it} />
            <div className="mt-3">
              <ActionBar item={it} kind="social" onRun={(action) => act(it.id, action)} onDone={(r) => { if (!r.ok) setErr(r.error || 'Errore') }} />
            </div>
          </article>
        ))}
      </div>
    </Shell>
  )
}
