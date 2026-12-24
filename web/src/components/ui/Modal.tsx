'use client'

import { useId, useRef } from 'react'
import { useFocusTrap } from '@/lib/use-focus-trap'

export type ModalProps = {
  open: boolean
  title: string
  onClose: () => void
  children: React.ReactNode
  footer?: React.ReactNode
  /** Nasconde la X quando la chiusura passa solo dai bottoni del footer. */
  showClose?: boolean
  describedBy?: string
}

/** Dialog centrato (mobile: bottom sheet) con focus trap, Esc e ritorno del focus. */
export function Modal({ open, title, onClose, children, footer, showClose = true, describedBy }: ModalProps) {
  const titleId = useId()
  const panelRef = useRef<HTMLDivElement | null>(null)
  const closeRef = useRef<HTMLButtonElement | null>(null)
  useFocusTrap(open, panelRef, onClose, { initialFocusRef: showClose ? closeRef : undefined })

  if (!open) return null

  return (
    <div className="fixed inset-0 z-[70] flex items-end justify-center p-4 sm:items-center">
      <div className="absolute inset-0 bg-black/60" onClick={onClose} aria-hidden="true" />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={describedBy}
        tabIndex={-1}
        className="relative w-full max-w-md rounded-t-xl border border-mc-border-strong bg-mc-bg p-4 shadow-2xl sm:rounded-xl"
      >
        <div className="flex items-start justify-between gap-3">
          <h2 id={titleId} className="text-base font-semibold">
            {title}
          </h2>
          {showClose && (
            <button ref={closeRef} type="button" className="btn-ghost btn-icon" aria-label="Chiudi" onClick={onClose}>
              <span aria-hidden="true">×</span>
            </button>
          )}
        </div>
        <div className="mt-2 text-sm text-mc-text-2">{children}</div>
        {footer && <div className="mt-4 flex flex-wrap justify-end gap-2">{footer}</div>}
      </div>
    </div>
  )
}
