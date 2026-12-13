'use client'
import { useEffect, useState } from 'react'
import { ActionBar, type ProposalAction } from '@/components/ActionBar'
import { SafeAction, type SafeActionResult } from '@/components/SafeAction'
import { Shell } from '@/components/Shell'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'
import { StatusBadge } from '@/components/StatusBadge'
import { Tabs } from '@/components/ui/Tabs'
import { itemSource, itemTitle, itemWhen } from '@/lib/preview'

const kinds = [['audit', 'Audit'], ['schedule', 'Schedule'], ['playlist', 'Playlist']] as const
type Kind = (typeof kinds)[number][0]

export default function YouTubePage() {
  const [kind, setKind] = useState<Kind>('audit')
  const [items, setItems] = useState<any[]>([])
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(true)
  const [toast, setToast] = useState('')

  async function load(k: Kind = kind) {
    setLoading(true); setErr('')
    const j = await fetch(`/api/gui/youtube/proposals?type=${k}`).then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) setItems(j.data?.items || [])
    else setErr(j.error || 'Errore')
    setLoading(false)
  }
  useEffect(() => { load(kind) }, [kind])
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(''), 4000); return () => clearTimeout(t) }, [toast])

  async function act(id: string, action: ProposalAction, platforms?: string[]): Promise<SafeActionResult> {
    const path = action === 'approve' ? 'apply' : action === 'ignore' ? 'ignore' : action
    const init: RequestInit = { method: 'POST' }
    if (action === 'retry') { init.headers = { 'Content-Type': 'application/json' }; init.body = JSON.stringify({ platforms: platforms || [] }) }
    const j = await fetch(`/api/gui/youtube/proposals/${encodeURIComponent(id)}/${path}?type=${kind}`, init).then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) {
      const msg = action === 'approve' ? 'Proposta approvata.' : action === 'ignore' ? 'Proposta ignorata.' : action === 'retry' ? 'Ripubblicazione richiesta.' : 'Proposta rimandata in approvazione.'
      setToast(msg)
      await load()
      return { ok: true }
    }
    return { ok: false, error: j.error || 'Errore' }
  }

  async function runAudit(): Promise<SafeActionResult> {
    const j = await fetch('/api/gui/youtube/audit/run', { method: 'POST' }).then((r) => r.json()).catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) { setToast('Audit avviato.'); return { ok: true } }
    return { ok: false, error: j.error || 'Errore' }
  }

  return (
    <Shell title="YouTube (audit/schedule/playlist)">
      <div aria-live="polite" className="sr-only">{toast}</div>
      {err && <ErrorBanner error={err} onRetry={() => load()} />}
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <Tabs
          label="Tipo di proposta YouTube"
          tabs={kinds.map(([k, label]) => ({ id: k, label }))}
          active={kind}
          onChange={(id) => setKind(id as Kind)}
        />
        <div className="ml-auto">
          <SafeAction
            label="Esegui audit"
            confirmTitle="Eseguire l’audit YouTube?"
            confirmLabel="Avvia audit"
            variant="secondary"
            preview={<p className="text-sm">L’audit analizza i video e crea nuove proposte. Non pubblica nulla: le proposte andranno approvate una per una.</p>}
            onRun={runAudit}
            onDone={(r) => { if (r.ok) void load(); else setErr(r.error || 'Errore') }}
          />
        </div>
      </div>
      {loading && <SkeletonList />}
      {!loading && !err && items.length === 0 && <EmptyState>Nessuna proposta per questo tipo.</EmptyState>}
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
            <div className="mt-3">
              <ActionBar item={it} kind="youtube" onRun={(action, platforms) => act(it.id, action, platforms)} onDone={(r) => { if (!r.ok) setErr(r.error || 'Errore') }} />
            </div>
          </article>
        ))}
      </div>
    </Shell>
  )
}
