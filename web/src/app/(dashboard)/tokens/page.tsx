'use client'

import { useEffect, useState } from 'react'
import { Shell } from '@/components/Shell'
import { ErrorBanner, SkeletonList } from '@/components/States'
import { StatusBadge } from '@/components/StatusBadge'
import { ToastRegion, type ToastItem } from '@/components/ui/Toast'
import { humanError } from '@/lib/errors'

export default function TokensPage() {
  const [tokens, setTokens] = useState<any>(null)
  const [subs, setSubs] = useState<any>(null)
  const [link, setLink] = useState<any>(null)
  const [err, setErr] = useState('')
  const [toast, setToast] = useState<Omit<ToastItem, 'id'> | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState('')

  async function load() {
    setLoading(true)
    const [t, c] = await Promise.all([
      fetch('/api/gui/tokens/status').then((r) => r.json()),
      fetch('/api/gui/costs/subscriptions').then((r) => r.json()),
    ])
    if (t.ok) setTokens(t.data)
    else setErr(t.error || 'Errore')
    if (c.ok) setSubs(c.data)
    else setErr(c.error || 'Errore')
    setLoading(false)
  }

  useEffect(() => {
    void load()
  }, [])

  useEffect(() => {
    if (!toast) return
    const timer = setTimeout(() => setToast(null), 4000)
    return () => clearTimeout(timer)
  }, [toast])

  async function refresh(channel: string) {
    setRefreshing(channel)
    const j = await fetch('/api/gui/tokens/refresh-link', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ channel }),
    }).then((r) => r.json())
    setRefreshing('')
    if (j.ok) {
      setLink(j.data)
      setToast({ tone: 'success', message: 'Link di rinnovo generato.' })
    } else {
      setToast({ tone: 'error', message: humanError(j.error).message })
    }
  }

  return (
    <Shell title="Token / Costi">
      <ToastRegion toasts={toast ? [{ id: 'tokens', ...toast }] : []} onDismiss={() => setToast(null)} />
      {err && <ErrorBanner error={err} onRetry={load} />}
      {loading && <SkeletonList rows={2} />}
      <div className="grid gap-4 md:grid-cols-2">
        <section className="card">
          <h2 className="mb-3 font-medium">Token YouTube</h2>
          {['itphonk', 'spim'].map((channel) => (
            <div key={channel} className="flex flex-wrap items-center justify-between gap-2 border-b border-mc-border py-2">
              <div>
                <div className="font-medium">{channel}</div>
                <div className="text-xs text-mc-text-2">
                  configurato: {String(tokens?.channels?.[channel]?.configured ?? 'non disponibile')}
                </div>
              </div>
              <button
                type="button"
                className="btn-secondary"
                disabled={refreshing === channel}
                aria-busy={refreshing === channel}
                onClick={() => refresh(channel)}
              >
                {refreshing === channel ? 'Generazione…' : 'Genera link refresh'}
              </button>
            </div>
          ))}
          <div className="mt-3 text-xs text-mc-text-2">
            State secret: {String(tokens?.oauth?.stateSecretConfigured ?? 'non disponibile')} · OAuth client:{' '}
            {String(tokens?.oauth?.clientConfigured ?? 'non disponibile')}
          </div>
          {link && (
            <div className="mt-3 text-sm">
              Link ({link.channel}, scade in {link.expiresInSeconds}s):{' '}
              <a href={link.url} target="_blank" rel="noreferrer">
                Apri consenso Google
              </a>
              <div className="mt-1 break-all text-xs text-mc-text-2">{link.url}</div>
            </div>
          )}
        </section>

        <section className="card">
          <h2 className="mb-3 font-medium">Costi / Abbonamenti</h2>
          <div className="mb-3 text-sm text-mc-text-2">
            Totale: {subs?.summary?.monthly_eur ?? 'non disponibile'} €/mese · {subs?.summary?.yearly_eur ?? 'non disponibile'} €/anno
          </div>
          <div className="space-y-2 text-sm">
            {(subs?.items || []).map((sub: any) => (
              <div key={sub.id} className="flex flex-wrap items-center justify-between gap-2 border-b border-mc-border pb-2 last:border-0">
                <span>{sub.service || sub.name || sub.id}</span>
                <span className="flex items-center gap-2 text-mc-text-2">
                  {sub.amount_eur ?? 0} € / {sub.frequency}
                  <StatusBadge status={sub.status} />
                </span>
              </div>
            ))}
            {!loading && (subs?.items || []).length === 0 && <p className="text-mc-text-2">Nessun abbonamento.</p>}
          </div>
        </section>
      </div>
    </Shell>
  )
}
