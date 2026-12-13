export type TimelineEvent = {
  id: string
  title: string
  detail?: string
  actor?: string
  date?: string
  tone?: 'neutral' | 'ok' | 'warn' | 'error' | 'info'
}

const DOT: Record<NonNullable<TimelineEvent['tone']>, string> = {
  neutral: 'bg-mc-text-3',
  ok: 'bg-mc-ok',
  warn: 'bg-mc-warn',
  error: 'bg-mc-bad',
  info: 'bg-mc-info',
}

/** Cronologia di un item: lista ordinata, data leggibile e dettaglio. */
export function Timeline({ events, label = 'Cronologia' }: { events: TimelineEvent[]; label?: string }) {
  if (events.length === 0) return <p className="text-sm text-mc-text-3">Nessun evento in cronologia.</p>
  return (
    <ol aria-label={label} className="space-y-3">
      {events.map((event) => (
        <li key={event.id} className="flex gap-3">
          <span aria-hidden="true" className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${DOT[event.tone ?? 'neutral']}`} />
          <div className="min-w-0">
            <div className="text-sm font-medium text-mc-text">{event.title}</div>
            {event.detail && <div className="text-sm text-mc-text-2">{event.detail}</div>}
            <div className="mt-0.5 text-xs text-mc-text-3">
              {[event.actor, event.date].filter(Boolean).join(' · ')}
              {event.date && <time dateTime={event.date} className="sr-only">{event.date}</time>}
            </div>
          </div>
        </li>
      ))}
    </ol>
  )
}
