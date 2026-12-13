'use client'

import { useId } from 'react'
import { Button } from './Button'
import { Modal } from './Modal'

export type ConfirmSheetProps = {
  open: boolean
  title: string
  /** Riepilogo breve di cosa cambia. */
  summary: React.ReactNode
  /** Conseguenze o avvertenze (facoltative). */
  consequences?: React.ReactNode
  confirmLabel?: string
  cancelLabel?: string
  pending?: boolean
  error?: string
  onConfirm: () => void
  onCancel: () => void
  children?: React.ReactNode
}

/**
 * Conferma di un'azione che esce dal sistema: titolo, riepilogo, conseguenze,
 * annulla e conferma. Non esegue nulla finché non si preme il bottone.
 */
export function ConfirmSheet({
  open,
  title,
  summary,
  consequences,
  confirmLabel = 'Conferma',
  cancelLabel = 'Annulla',
  pending = false,
  error,
  onConfirm,
  onCancel,
  children,
}: ConfirmSheetProps) {
  const summaryId = useId()
  return (
    <Modal
      open={open}
      title={title}
      onClose={pending ? () => {} : onCancel}
      showClose={false}
      describedBy={summaryId}
      footer={
        <>
          <Button variant="secondary" onClick={onCancel} disabled={pending}>
            {cancelLabel}
          </Button>
          <Button onClick={onConfirm} loading={pending} loadingLabel="Invio…">
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div id={summaryId} className="space-y-2">
        <div>{summary}</div>
        {consequences && <div className="text-xs text-mc-text-3">{consequences}</div>}
        {children}
        {error && (
          <div role="alert" className="rounded-md border border-mc-bad bg-[var(--mc-bad-bg)] p-2 text-sm text-mc-bad">
            {error}
          </div>
        )}
      </div>
    </Modal>
  )
}
