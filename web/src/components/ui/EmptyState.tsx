export type EmptyStateProps = {
  title?: string
  description?: string
  icon?: React.ReactNode
  action?: React.ReactNode
  children?: React.ReactNode
}

/** Vuoto: nessun dato (non è un errore e non è un caricamento). */
export function EmptyState({ title, description, icon, action, children }: EmptyStateProps) {
  return (
    <div className="rounded-lg border border-mc-border bg-mc-surface p-6 text-center text-sm text-mc-text-2">
      {icon && (
        <div aria-hidden="true" className="mb-2 text-2xl">
          {icon}
        </div>
      )}
      {title && <p className="font-medium text-mc-text">{title}</p>}
      {description && <p className="mt-1">{description}</p>}
      {children}
      {action && <div className="mt-3 flex justify-center">{action}</div>}
    </div>
  )
}
