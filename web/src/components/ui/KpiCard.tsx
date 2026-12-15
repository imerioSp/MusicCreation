import { Skeleton } from './Skeleton'

export type KpiTone = 'neutral' | 'warn' | 'error' | 'ok'

const TONE_CLASS: Record<KpiTone, string> = {
  neutral: 'border-mc-border',
  warn: 'border-mc-warn',
  error: 'border-mc-bad',
  ok: 'border-mc-ok',
}

export type KpiCardProps = {
  label: string
  value?: number | string | null
  delta?: string
  hint?: string
  tone?: KpiTone
  loading?: boolean
  onClick?: () => void
}

/**
 * KPI con valore esplicito: "Non disponibile" quando manca il dato,
 * skeleton durante il caricamento. Mai un trattino ambiguo.
 */
export function KpiCard({ label, value, delta, hint, tone = 'neutral', loading = false, onClick }: KpiCardProps) {
  const available = value !== null && value !== undefined && value !== ''
  const content = (
    <>
      <div className="text-xs text-mc-text-2">{label}</div>
      {loading ? (
        <Skeleton variant="kpi" className="mt-2" />
      ) : (
        <div className="mt-1 text-3xl font-semibold text-mc-text">{available ? value : 'Non disponibile'}</div>
      )}
      {delta && <div className="mt-1 text-xs text-mc-text-2">{delta}</div>}
      {hint && <div className="mt-1 text-xs text-mc-text-3">{hint}</div>}
    </>
  )
  const className = `block w-full rounded-xl border bg-mc-surface p-4 text-left ${TONE_CLASS[tone]}`
  // In caricamento il nome accessibile non deve annunciare «non disponibile».
  const stateLabel = loading ? 'in caricamento' : available ? value : 'non disponibile'
  if (onClick) {
    return (
      <button
        type="button"
        onClick={onClick}
        className={`${className} hover:border-mc-brand`}
        aria-busy={loading || undefined}
        aria-label={`${label}: ${stateLabel}. Apri elenco`}
      >
        {content}
      </button>
    )
  }
  return <div className={className}>{content}</div>
}
