'use client'
import { outcomeSummary, platformOutcomes } from '@/lib/platforms'

const STATE_CLASS = { ok: 'badge-ok', error: 'badge-error', pending: 'badge-neutral' } as const
const STATE_ICON = { ok: '✓', error: '■', pending: '…' } as const
const STATE_LABEL = { ok: 'Pubblicata', error: 'Errore', pending: 'In attesa' } as const
const SUMMARY_CLASS = { ok: 'badge-ok', error: 'badge-error', pending: 'badge-pending', neutral: 'badge-neutral' } as const
const SUMMARY_ICON = { ok: '✓', error: '■', pending: '◐', neutral: '…' } as const

export function PlatformStatusList({ item, onRetry }: { item: any; onRetry?: (platform: string) => void }) {
  const outcomes = platformOutcomes(item)
  if (outcomes.length === 0) return null
  const summary = outcomeSummary(outcomes)
  return (
    <div className="mt-2 rounded-lg border border-mc-border bg-mc-surface-2 p-2">
      <div className="flex flex-wrap items-center gap-2 text-xs text-mc-text-3">
        <span className="font-medium text-mc-text-2">Piattaforme</span>
        <span className={`badge ${SUMMARY_CLASS[summary.tone]}`}>
          <span aria-hidden="true">{SUMMARY_ICON[summary.tone]}</span> {summary.label}
        </span>
        <span>{summary.done} di {summary.total} completate</span>
      </div>
      <ul className="mt-1 space-y-1">
        {outcomes.map((o) => (
          <li key={o.platform} className="flex items-start gap-2 text-xs">
            <span className={`badge ${STATE_CLASS[o.state]}`}>
              <span aria-hidden="true">{STATE_ICON[o.state]}</span>
              {STATE_LABEL[o.state]}
            </span>
            <span className="font-medium text-mc-text-2">{o.label}</span>
            <span className="min-w-0 flex-1 truncate text-mc-text-3" title={o.detail || undefined}>{o.detail || 'Nessun esito ancora'}</span>
            {o.state === 'error' && onRetry && (
              <button type="button" className="btn-secondary min-h-[44px] px-2 py-0 text-xs" onClick={() => onRetry(o.platform)}>
                Riprova
              </button>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}
