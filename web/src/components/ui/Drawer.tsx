'use client'

import { useId, useRef } from 'react'
import { useFocusTrap } from '@/lib/use-focus-trap'

export type DrawerProps = {
  open: boolean
  title: string
  onClose: () => void
  children: React.ReactNode
  side?: 'left' | 'right'
  /** Titolo visibile o solo per screen reader. */
  hideTitle?: boolean
  id?: string
  /** Classi di larghezza del pannello (default: 20rem, max 90vw). */
  widthClass?: string
}

/** Drawer laterale con focus trap, Esc, overlay, scroll lock e ritorno del focus. */
export function Drawer({ open, title, onClose, children, side = 'left', hideTitle = false, id, widthClass = 'w-[min(20rem,90vw)]' }: DrawerProps) {
  const titleId = useId()
  const panelRef = useRef<HTMLDivElement | null>(null)
  const closeRef = useRef<HTMLButtonElement | null>(null)
  useFocusTrap(open, panelRef, onClose, { initialFocusRef: closeRef })

  if (!open) return null

  return (
    <div className="fixed inset-0 z-50">
      <div className="absolute inset-0 bg-black/60" onClick={onClose} aria-hidden="true" />
      <div
        ref={panelRef}
        id={id}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className={`absolute top-0 flex h-full ${widthClass} flex-col overflow-y-auto border-mc-border bg-mc-bg p-4 ${
          side === 'left' ? 'left-0 border-r' : 'right-0 border-l'
        }`}
      >
        <div className="mb-4 flex items-start justify-between gap-3">
          <h2 id={titleId} className={hideTitle ? 'sr-only' : 'text-lg font-semibold'}>
            {title}
          </h2>
          <button ref={closeRef} type="button" className="btn-secondary btn-icon" aria-label="Chiudi" onClick={onClose}>
            <span aria-hidden="true">×</span>
          </button>
        </div>
        {children}
      </div>
    </div>
  )
}
