export type SkeletonVariant = 'row' | 'card' | 'kpi'

const HEIGHT: Record<SkeletonVariant, string> = { row: 'h-4', card: 'h-24', kpi: 'h-8' }

/**
 * Segnaposto di caricamento. Il wrapper è `aria-busy` e annuncia lo stato
 * con testo per screen reader, non solo con l'animazione.
 */
export function Skeleton({ variant = 'row', className = '' }: { variant?: SkeletonVariant; className?: string }) {
  return <div aria-hidden="true" className={`skeleton ${HEIGHT[variant]} w-full ${className}`} />
}

export function SkeletonList({ rows = 3, label = 'Caricamento in corso…' }: { rows?: number; label?: string }) {
  return (
    <div role="status" aria-busy="true" className="space-y-3">
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }).map((_, index) => (
        <div key={index} className="rounded-lg border border-mc-border p-3">
          <Skeleton variant="row" className="mb-2 w-3/4" />
          <Skeleton variant="row" className="w-1/2" />
        </div>
      ))}
    </div>
  )
}
