'use client'

import { useCallback, useEffect, useState } from 'react'
import { Shell } from '@/components/Shell'
import { EmptyState, ErrorBanner, SkeletonList } from '@/components/States'
import { StatusBadge } from '@/components/StatusBadge'
import { ToastRegion, type ToastItem } from '@/components/ui/Toast'
import { humanError } from '@/lib/errors'
import { CHANNELS, channelLabel } from '@/lib/channels'
import { frequencyLabel } from '@/lib/format'

/** Ogni chiamata degrada a `{ ok: false }`: un errore di rete non blocca il caricamento. */
function jget(url: string) {
  return fetch(url)
    .then((r) => r.json())
    .catch((e) => ({ ok: false, error: String(e) }))
}

function yesNo(value: unknown): string {
  if (value === true) return 'Sì'
  if (value === false) return 'No'
  return 'non disponibile'
}

export default function TokensPage() {
  const [tokens, setTokens] = useState<any>(null)
  const [subs, setSubs] = useState<any>(null)
  const [link, setLink] = useState<any>(null)
  const [err, setErr] = useState('')
  const [toast, setToast] = useState<Omit<ToastItem, 'id'> | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setErr('')
    const [t, c] = await Promise.all([jget('/api/gui/tokens/status'), jget('/api/gui/costs/subscriptions')])
    if (t.ok) setTokens(t.data)
    if (c.ok) setSubs(c.data)
    const errors = [t.ok ? '' : `Token: ${humanError(t.error).message}`, c.ok ? '' : `Costi: ${humanError(c.error).message}`].filter(Boolean)
    setErr(errors.join(' '))
    setLoading(false)
  }, [])

  useEffect(() => {
    void load()
  }, [load])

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
    })
      .then((r) => r.json())
      .catch((e) => ({ ok: false, error: String(e) }))
    setRefreshing('')
    if (j.ok) {
      setLink(j.data)
      setToast({ tone: 'success', message: 'Link di rinnovo generato.' })
    } else {
      setToast({ tone: 'error', message: humanError(j.error).message })
    }
  }

  const linkMinutes = link?.expiresInSeconds ? Math.max(1, Math.round(Number(link.expiresInSeconds) / 60)) : null

  return (
    <Shell title="Token / Costi">
      <ToastRegion toasts={toast ? [{ id: 'tokens', ...toast }] : []} onDismiss={() => setToast(null)} />
      <p role="status" className="sr-only">
        {loading ? 'Caricamento token e costi…' : err ? 'Caricamento non riuscito.' : 'Token e costi aggiornati.'}
      </p>
      {err && <ErrorBanner error={err} onRetry={() => void load()} />}
      {loading && <SkeletonList rows={2} />}
      {!loading && (
        <div className="grid gap-4 md:grid-cols-2">
          <section className="card">
            <h2 className="mb-3 font-medium">Token YouTube</h2>
            {CHANNELS.map(({ slug: channel, label }) => (
              <div key={channel} className="flex flex-wrap items-center justify-between gap-2 border-b border-mc-border py-2">
                <div>
                  <div className="font-medium">{label}</div>
                  <div className="text-xs text-mc-text-2">configurato: {yesNo(tokens?.channels?.[channel]?.configured)}</div>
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
              State secret: {yesNo(tokens?.oauth?.stateSecretConfigured)} · OAuth client: {yesNo(tokens?.oauth?.clientConfigured)}
            </div>
            <p className="mt-2 text-xs text-mc-text-3">
              La GUI non riceve una data di scadenza del refresh token: se la pubblicazione smette di funzionare, rigeneralo con il link.
            </p>
            {link && (
              <div className="mt-3 rounded-lg border border-mc-border-strong bg-mc-surface-2 p-3 text-sm">
                <div className="font-medium">
                  Link per {channelLabel(link.channel)}
                  {linkMinutes ? ` · valido ${linkMinutes} minuti` : ''}
                </div>
                <a href={link.url} target="_blank" rel="noreferrer" className="link-touch mt-1">
                  Apri consenso Google ↗
                </a>
                <div className="mt-1 break-all text-xs text-mc-text-2">{link.url}</div>
                <ol className="mt-2 list-decimal space-y-1 pl-4 text-xs text-mc-text-2">
                  <li>Autorizza il canale giusto nella pagina Google.</li>
                  <li>
                    Copia il refresh token mostrato una sola volta nelle variabili d’ambiente del server come <code>{link.envName || 'YT_REFRESH_TOKEN_<CANALE>'}</code>.
                  </li>
                  <li>Chiudi la pagina: il server non conserva il token.</li>
                </ol>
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
                    {sub.amount_eur ?? 0} € · {frequencyLabel(sub.frequency)}
                    <StatusBadge status={sub.status} />
                  </span>
                </div>
              ))}
            </div>
            {!loading && (subs?.items || []).length === 0 && <EmptyState>Nessun abbonamento registrato.</EmptyState>}
          </section>
        </div>
      )}
    </Shell>
  )
}
