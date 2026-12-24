import { Button } from './Button'

export type ToastTone = 'success' | 'error' | 'info'
export type ToastItem = { id: string; tone: ToastTone; message: string; actionLabel?: string; onAction?: () => void }

const TONE_CLASS: Record<ToastTone, string> = {
  success: 'toast-success',
  error: 'toast-error',
  info: 'toast-info',
}

const TONE_ICON: Record<ToastTone, string> = { success: '✓', error: '■', info: 'i' }

/** Toast singolo: regione live, icona decorativa e testo sempre visibile. */
export function Toast({ tone, message, actionLabel, onAction, onDismiss }: Omit<ToastItem, 'id'> & { onDismiss?: () => void }) {
  return (
    <div className={`toast ${TONE_CLASS[tone]}`} role={tone === 'error' ? 'alert' : 'status'}>
      <span aria-hidden="true" className="mt-0.5 font-semibold">
        {TONE_ICON[tone]}
      </span>
      <span className="min-w-0 flex-1">{message}</span>
      {actionLabel && onAction && (
        <Button variant="ghost" className="min-h-[44px] px-2" onClick={onAction}>
          {actionLabel}
        </Button>
      )}
      {onDismiss && (
        <button type="button" className="btn-ghost btn-icon" aria-label="Chiudi notifica" onClick={onDismiss}>
          <span aria-hidden="true">×</span>
        </button>
      )}
    </div>
  )
}

/** Contenitore delle notifiche: una sola regione live per tutti i toast. */
export function ToastRegion({ toasts, onDismiss }: { toasts: ToastItem[]; onDismiss?: (id: string) => void }) {
  return (
    <div role="region" aria-label="Notifiche" className="pointer-events-none fixed bottom-20 right-4 z-[80] flex w-[min(26rem,calc(100vw-2rem))] flex-col gap-2 md:bottom-4">
      {toasts.map((toast) => (
        <div key={toast.id} className="pointer-events-auto">
          <Toast {...toast} onDismiss={onDismiss ? () => onDismiss(toast.id) : undefined} />
        </div>
      ))}
    </div>
  )
}
