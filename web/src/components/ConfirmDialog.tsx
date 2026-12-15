'use client'

import { useId } from 'react'
import { Button } from './ui/Button'
import { Modal } from './ui/Modal'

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
 * Dialog di conferma accessibile, con lo stesso aspetto di `ui/ConfirmSheet`:
 * focus trap condiviso, Esc, scroll lock e ritorno del focus al trigger.
 * Annulla e Esc restano attivi anche mentre l'azione è in corso; solo la
 * conferma è bloccata per evitare doppi invii.
 */
export function ConfirmDialog({ open, title, confirmLabel = 'Conferma', pending = false, error, onConfirm, onCancel, children }: ConfirmDialogProps) {
  const bodyId = useId()

  return (
    <Modal
      open={open}
      title={title}
      onClose={onCancel}
      showClose={false}
      describedBy={bodyId}
      footer={
        <>
          <Button type="button" variant="secondary" onClick={onCancel}>
            Annulla
          </Button>
          <Button type="button" onClick={onConfirm} loading={pending} loadingLabel="Invio…">
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div id={bodyId} className="space-y-2">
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
