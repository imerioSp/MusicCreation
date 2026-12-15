'use client'
import { useId, useRef } from 'react'
import { useFocusTrap } from '@/lib/use-focus-trap'

type ConfirmDialogProps = {
  open: boolean
  title: string
  confirmLabel?: string
  pending?: boolean
  error?: string
  onConfirm: () => void
  onCancel: () => void
  children: React.ReactNode
}

/**
 * Dialog di conferma accessibile: focus trap condiviso, Esc, scroll lock e
 * ritorno del focus al trigger. Annulla e Esc restano attivi anche mentre
 * l'azione è in corso; solo la conferma è bloccata per evitare doppi invii.
 */
export function ConfirmDialog({ open, title, confirmLabel = 'Conferma', pending = false, error, onConfirm, onCancel, children }: ConfirmDialogProps) {
  const titleId = useId()
  const panelRef = useRef<HTMLDivElement | null>(null)
  const cancelRef = useRef<HTMLButtonElement | null>(null)
  useFocusTrap(open, panelRef, onCancel, { initialFocusRef: cancelRef })

  if (!open) return null

  return (
    <div className="fixed inset-0 z-[70] flex items-end justify-center p-4 sm:items-center">
      <div className="absolute inset-0 bg-black/60" onClick={onCancel} aria-hidden="true"></div>
      <div ref={panelRef} role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1} className="relative w-full max-w-md rounded-xl border border-slate-700 bg-slate-950 p-4 shadow-2xl">
        <h2 id={titleId} className="text-base font-semibold">{title}</h2>
        <div className="mt-2 text-sm text-slate-300">{children}</div>
        {error && <div role="alert" className="mt-3 rounded-lg border border-rose-800 bg-rose-950/40 p-2 text-sm text-rose-300">{error}</div>}
        <div className="mt-4 flex justify-end gap-2">
          <button ref={cancelRef} type="button" className="btn-secondary" onClick={onCancel}>Annulla</button>
          <button type="button" className="btn" onClick={onConfirm} disabled={pending} aria-busy={pending}>
            {pending ? 'Invio…' : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  )
}
