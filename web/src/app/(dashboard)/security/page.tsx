'use client'

import { useCallback, useEffect, useState } from 'react'
import { Shell } from '@/components/Shell'
import { ErrorBanner, SkeletonList } from '@/components/States'

const ROWS: [string, string][] = [
  ['Telegram webhook secret', 'telegramWebhookSecretConfigured'],
  ['ALLOWED_USER_ID configurato', 'allowedUserConfigured'],
  ['YT_OAUTH_STATE_SECRET configurato', 'ytOauthStateSecretConfigured'],
  ['INTERNAL_API_SECRET configurato', 'internalApiSecretConfigured'],
]

export default function SecurityPage() {
  const [data, setData] = useState<any>(null)
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(true)

  const load = useCallback(async () => {
    setLoading(true)
    setErr('')
    const j = await fetch('/api/gui/security/webhook')
      .then((r) => r.json())
      .catch((e) => ({ ok: false, error: String(e) }))
    if (j.ok) setData(j.data)
    else setErr(j.error || 'Errore')
    setLoading(false)
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  return (
    <Shell title="Sicurezza / Webhook">
      <p role="status" className="sr-only">
        {loading ? 'Verifica dei secret in corso…' : err ? 'Verifica non riuscita.' : 'Verifica completata.'}
      </p>
      {err && <ErrorBanner error={err} onRetry={() => void load()} />}
      {loading && <SkeletonList rows={1} />}
      {!loading && !err && (
        <div className="card space-y-2">
          {ROWS.map(([label, key]) => {
            const value = data?.[key]
            return (
              <div key={key} className="flex justify-between gap-3 border-b border-mc-border py-2 text-sm">
                <span>{label}</span>
                {typeof value === 'boolean' ? (
                  <span className={value ? 'text-mc-ok' : 'text-mc-bad'}>{value ? 'OK' : 'MANCANTE'}</span>
                ) : (
                  <span className="text-mc-text-3">Non disponibile</span>
                )}
              </div>
            )
          })}
          <p className="pt-2 text-xs text-mc-text-3">I valori dei secret non vengono mai esposti. Webhook Telegram fail-closed (secret + allowlist).</p>
        </div>
      )}
    </Shell>
  )
}
