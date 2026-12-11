'use client'
import { useEffect, useId, useRef } from 'react'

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

/** Dialog di conferma accessibile: focus trap, Esc, ritorno del focus al trigger. */
export function ConfirmDialog({ open, title, confirmLabel = 'Conferma', pending = false, error, onConfirm, onCancel, children }: ConfirmDialogProps) {
  const titleId = useId()
  const panelRef = useRef<HTMLDivElement | null>(null)
  const cancelRef = useRef<HTMLButtonElement | null>(null)
  const triggerRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    if (!open) return
    triggerRef.current = document.activeElement as HTMLElement | null
    cancelRef.current?.focus()
    const trigger = triggerRef.current
    return () => { trigger?.focus?.() }
  }, [open])

  useEffect(() => {
    if (!open) return
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape' && !pending) { e.preventDefault(); onCancel(); return }
      if (e.key !== 'Tab') return
      const root = panelRef.current
      if (!root) return
      const focusables = Array.from(root.querySelectorAll<HTMLElement>('button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'))
      if (focusables.length === 0) return
      const first = focusables[0]
      const last = focusables[focusables.length - 1]
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus() }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus() }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, pending, onCancel])

  if (!open) return null

  return (
    <div className="fixed inset-0 z-[70] flex items-end justify-center p-4 sm:items-center">
      <div className="absolute inset-0 bg-black/60" onClick={pending ? undefined : onCancel} aria-hidden="true"></div>
      <div ref={panelRef} role="dialog" aria-modal="true" aria-labelledby={titleId} className="relative w-full max-w-md rounded-xl border border-slate-700 bg-slate-950 p-4 shadow-2xl">
        <h2 id={titleId} className="text-base font-semibold">{title}</h2>
        <div className="mt-2 text-sm text-slate-300">{children}</div>
        {error && <div role="alert" className="mt-3 rounded-lg border border-rose-800 bg-rose-950/40 p-2 text-sm text-rose-300">{error}</div>}
        <div className="mt-4 flex justify-end gap-2">
          <button ref={cancelRef} type="button" className="btn-secondary" onClick={onCancel} disabled={pending}>Annulla</button>
          <button type="button" className="btn" onClick={onConfirm} disabled={pending} aria-busy={pending}>
            {pending ? 'Invio…' : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  )
}
