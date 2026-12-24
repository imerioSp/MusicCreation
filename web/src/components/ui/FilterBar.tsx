'use client'

import { useId, useState } from 'react'

export type FilterChip = { id: string; label: string; count?: number }

export type FilterBarProps = {
  chips: FilterChip[]
  active: string[]
  onChange: (next: string[]) => void
  onReset?: () => void
  resultCount?: number
  label?: string
  /** Forza la visibilità di "Azzera filtri" quando ci sono filtri fuori dalle chip. */
  dirty?: boolean
  children?: React.ReactNode
}

/**
 * Filtri a chip: ogni chip è un bottone con `aria-pressed`.
 * "Azzera filtri" compare solo con filtri attivi; il conteggio è annunciato.
 */
export function FilterBar({ chips, active, onChange, onReset, resultCount, label = 'Filtri', dirty, children }: FilterBarProps) {
  const hasActive = dirty ?? active.length > 0
  // Su mobile i campi aggiuntivi partono chiusi, così i risultati restano in vista.
  const [open, setOpen] = useState(false)
  const panelId = useId()
  function toggle(id: string) {
    onChange(active.includes(id) ? active.filter((item) => item !== id) : [...active, id])
  }
  return (
    <div role="group" aria-label={label} className="mb-4 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        {chips.map((chip) => (
          <button key={chip.id} type="button" className="chip" aria-pressed={active.includes(chip.id)} onClick={() => toggle(chip.id)}>
            {chip.label}
            {typeof chip.count === 'number' && <span className="text-xs text-mc-text-3">{chip.count}</span>}
          </button>
        ))}
        {hasActive && onReset && (
          <button type="button" className="btn-ghost" onClick={onReset}>
            Azzera filtri
          </button>
        )}
      </div>
      {children && (
        <>
          <button type="button" className="btn-secondary md:hidden" aria-expanded={open} aria-controls={panelId} onClick={() => setOpen((value) => !value)}>
            {open ? 'Nascondi filtri' : 'Altri filtri'}
          </button>
          <div id={panelId} className={open ? 'block' : 'hidden md:block'}>
            {children}
          </div>
        </>
      )}
      {typeof resultCount === 'number' && (
        <p aria-live="polite" className="text-xs text-mc-text-3">
          {resultCount === 1 ? '1 risultato' : `${resultCount} risultati`}
        </p>
      )}
    </div>
  )
}
