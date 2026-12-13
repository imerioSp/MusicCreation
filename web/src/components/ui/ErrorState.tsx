import { humanError } from '@/lib/errors'
import { Button } from './Button'

export type ErrorStateProps = {
  error?: string | null
  title?: string
  onRetry?: () => void
  retryLabel?: string
}

/** Errore: messaggio umano, codice tecnico secondario e azione di riprova. */
export function ErrorState({ error, title, onRetry, retryLabel = 'Riprova' }: ErrorStateProps) {
  const human = humanError(error)
  return (
    <div role="alert" className="rounded-lg border border-mc-bad bg-[var(--mc-bad-bg)] p-3 text-sm text-mc-bad">
      {title && <div className="font-medium">{title}</div>}
      <div>{human.message}</div>
      {human.detail && <div className="mt-1 break-words text-xs opacity-90">Dettaglio tecnico: {human.detail}</div>}
      {onRetry && (
        <Button variant="secondary" className="mt-2" onClick={onRetry}>
          {retryLabel}
        </Button>
      )}
    </div>
  )
}

/** Nome storico usato dalle pagine: stessa cosa di ErrorState. */
export const ErrorBanner = ErrorState
