'use client'
import { useState } from 'react'
import { ConfirmDialog } from './ConfirmDialog'
import { humanError } from '@/lib/errors'
import { isUnauthorized, notifySessionExpired } from '@/lib/session-expiry'

export type SafeActionResult = { ok: boolean; error?: string }

type SafeActionProps = {
  label: string
  confirmTitle: string
  confirmLabel?: string
  preview: React.ReactNode
  onRun: () => Promise<SafeActionResult>
  onDone?: (result: SafeActionResult) => void
  variant?: 'primary' | 'secondary' | 'ghost'
  disabled?: boolean
  className?: string
}

/**
 * Azione sicura: anteprima → conferma → in corso → esito → riprova.
 * Non esegue nulla al primo click.
 */
export function SafeAction({ label, confirmTitle, confirmLabel, preview, onRun, onDone, variant = 'primary', disabled, className }: SafeActionProps) {
  const [open, setOpen] = useState(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const buttonClass = variant === 'primary' ? 'btn' : variant === 'secondary' ? 'btn-secondary' : 'btn-ghost'

  async function run() {
    setPending(true)
    setError('')
    const result = await onRun()
    setPending(false)
    onDone?.(result)
    if (result.ok) setOpen(false)
    // 401: chiudi la conferma e apri il re-login senza perdere bozza e selezione.
    else if (isUnauthorized(result.error)) {
      setOpen(false)
      notifySessionExpired()
    } else setError(humanError(result.error).message)
  }

  return (
    <>
      <button type="button" className={`${buttonClass} ${className || ''}`} disabled={disabled} onClick={() => { setError(''); setOpen(true) }} aria-haspopup="dialog">
        {label}
      </button>
      <ConfirmDialog
        open={open}
        title={confirmTitle}
        confirmLabel={error ? 'Riprova' : confirmLabel || label}
        pending={pending}
        error={error}
        onConfirm={run}
        onCancel={() => setOpen(false)}
      >
        {preview}
      </ConfirmDialog>
    </>
  )
}
