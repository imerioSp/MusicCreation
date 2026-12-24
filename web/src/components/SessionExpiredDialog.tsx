'use client'

import { useEffect, useId, useRef, useState } from 'react'
import { Modal } from './ui/Modal'

type SessionExpiredDialogProps = {
  open: boolean
  onClose: () => void
  /** Chiamato dopo un login riuscito: la pagina resta com'è e si può riprovare. */
  onLoggedIn?: () => void
}

/**
 * Accesso rapido quando una risposta 401 interrompe un'azione.
 * Non naviga: bozza, selezione ed esiti già ottenuti restano nello stato della pagina.
 */
export function SessionExpiredDialog({ open, onClose, onLoggedIn }: SessionExpiredDialogProps) {
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const passwordRef = useRef<HTMLInputElement | null>(null)
  const formId = useId()
  const descriptionId = useId()

  // Alla chiusura non resta né la password né l'errore: riaprendo si riparte puliti.
  useEffect(() => {
    if (!open) {
      setPassword('')
      setError('')
      setLoading(false)
    }
  }, [open])

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    if (!password || loading) return
    setLoading(true)
    setError('')
    const response = await fetch('/api/gui/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
    }).catch(() => null)
    const json = response ? await response.json().catch(() => null) : null
    setLoading(false)
    if (!response?.ok || !json?.ok) {
      setError(
        response?.status === 429
          ? 'Troppi tentativi di accesso: attendi qualche minuto e riprova.'
          : 'Password non valida. Controlla e riprova.',
      )
      return
    }
    setPassword('')
    onLoggedIn?.()
  }

  return (
    <Modal
      open={open}
      title="Sessione scaduta"
      onClose={loading ? () => undefined : onClose}
      showClose={false}
      describedBy={descriptionId}
      footer={
        <>
          <button type="button" className="btn-secondary" onClick={onClose} disabled={loading}>
            Annulla
          </button>
          <button type="submit" form={formId} className="btn" disabled={loading || !password} aria-busy={loading}>
            {loading ? 'Accesso…' : 'Accedi'}
          </button>
        </>
      }
    >
      <p id={descriptionId}>
        La sessione è scaduta. La bozza, la selezione e gli esiti restano qui: accedi di nuovo per continuare senza
        reinserire i dati.
      </p>
      <form id={formId} method="post" onSubmit={submit} className="mt-3 space-y-2">
        <label className="label" htmlFor="session-password">
          Password
        </label>
        <input
          ref={passwordRef}
          id="session-password"
          name="password"
          type="password"
          autoComplete="current-password"
          className="input"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? 'session-error' : undefined}
        />
        {error && (
          <div id="session-error" role="alert" className="text-sm text-mc-bad">
            {error}
          </div>
        )}
      </form>
    </Modal>
  )
}
