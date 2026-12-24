'use client'

import { useEffect, useId, useState } from 'react'
import { REPLY_MAX, replyCounter } from '@/lib/comments-model'
import { Button } from './Button'

export type ReplyEditorCan = Partial<Record<'draft' | 'approve' | 'ignore' | 'spam', boolean>>

export type ReplyEditorProps = {
  value: string
  onChange: (value: string) => void
  onSaveDraft: () => void
  onApprove: () => void
  onIgnore: () => void
  onSpam: () => void
  pendingAction?: string
  can?: ReplyEditorCan
  platform?: string
  error?: string
}

/**
 * Editor della risposta: label associata, contatore annunciato con debounce,
 * limite esplicito e azioni con stato "in corso".
 */
export function ReplyEditor({
  value,
  onChange,
  onSaveDraft,
  onApprove,
  onIgnore,
  onSpam,
  pendingAction = '',
  can = {},
  platform,
  error,
}: ReplyEditorProps) {
  const textareaId = useId()
  const counterId = useId()
  const errorId = useId()
  const [announcement, setAnnouncement] = useState('')
  const counter = replyCounter(value)
  const busy = Boolean(pendingAction)

  useEffect(() => {
    const timer = setTimeout(() => setAnnouncement(counter.text), 600)
    return () => clearTimeout(timer)
  }, [counter.text])

  const canSave = can.draft !== false && value.trim().length > 0 && !counter.over
  const canApprove = can.approve !== false && value.trim().length > 0 && !counter.over

  return (
    <section aria-labelledby={`${textareaId}-title`} className="space-y-2">
      <h3 id={`${textareaId}-title`} className="text-sm font-medium text-mc-text">
        Risposta proposta
      </h3>
      <label htmlFor={textareaId} className="label">
        Testo della risposta
      </label>
      <textarea
        id={textareaId}
        className="input min-h-[120px]"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        aria-describedby={`${counterId}${error ? ` ${errorId}` : ''}`}
        aria-invalid={error ? true : undefined}
        placeholder="Scrivi o modifica la risposta…"
      />
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span id={counterId} className={counter.over ? 'text-mc-bad' : 'text-mc-text-3'}>
          {counter.text}
          {counter.over && `: togli ${counter.length - REPLY_MAX} caratteri`}
        </span>
        <span aria-live="polite" className="sr-only">
          {announcement}
        </span>
      </div>
      {error && (
        <p id={errorId} role="alert" className="text-sm text-mc-bad">
          {error}
        </p>
      )}
      <p className="text-xs text-mc-text-3">
        {platform ? `Con «Approva e avvia invio» parte il job di invio su ${platform}.` : 'Con «Approva e avvia invio» parte il job di invio.'} Non è annullabile da qui.
      </p>
      <div className="flex flex-wrap gap-2">
        <Button variant="secondary" onClick={onSaveDraft} disabled={!canSave || busy} loading={pendingAction === 'draft'} loadingLabel="Salvataggio…">
          Salva bozza
        </Button>
        <Button onClick={onApprove} disabled={!canApprove || busy} loading={pendingAction === 'approve'} loadingLabel="Invio…">
          Approva e avvia invio
        </Button>
        <Button variant="ghost" onClick={onIgnore} disabled={can.ignore === false || busy}>
          Ignora
        </Button>
        <Button variant="danger" onClick={onSpam} disabled={can.spam === false || busy}>
          Segna spam
        </Button>
      </div>
    </section>
  )
}
