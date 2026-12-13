'use client'

import { useRef } from 'react'

export type TabItem = { id: string; label: string; count?: number }

export type TabsProps = {
  tabs: TabItem[]
  active: string
  onChange: (id: string) => void
  label: string
  /** id del pannello controllato dal tab attivo (facoltativo). */
  panelId?: string
}

/**
 * Tab con semantica completa: tablist/tab, aria-selected, roving tabindex
 * e frecce ←/→/Home/End. Usare `aria-pressed` per semplici toggle.
 */
export function Tabs({ tabs, active, onChange, label, panelId }: TabsProps) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({})
  const activeIndex = Math.max(0, tabs.findIndex((tab) => tab.id === active))

  function focusAt(index: number) {
    const next = tabs[(index + tabs.length) % tabs.length]
    refs.current[next.id]?.focus()
    onChange(next.id)
  }

  function onKeyDown(event: React.KeyboardEvent<HTMLButtonElement>, index: number) {
    if (event.key === 'ArrowRight') {
      event.preventDefault()
      focusAt(index + 1)
    } else if (event.key === 'ArrowLeft') {
      event.preventDefault()
      focusAt(index - 1)
    } else if (event.key === 'Home') {
      event.preventDefault()
      focusAt(0)
    } else if (event.key === 'End') {
      event.preventDefault()
      focusAt(tabs.length - 1)
    }
  }

  return (
    <div role="tablist" aria-label={label} className="flex flex-wrap gap-1 border-b border-mc-border">
      {tabs.map((tab, index) => {
        const selected = tab.id === active
        return (
          <button
            key={tab.id}
            ref={(node) => {
              refs.current[tab.id] = node
            }}
            type="button"
            role="tab"
            id={`tab-${tab.id}`}
            aria-selected={selected}
            aria-controls={selected && panelId ? panelId : undefined}
            tabIndex={selected ? 0 : -1}
            className="tab"
            onClick={() => onChange(tab.id)}
            onKeyDown={(event) => onKeyDown(event, index)}
          >
            {tab.label}
            {typeof tab.count === 'number' && <span className="text-xs text-mc-text-3">{tab.count}</span>}
          </button>
        )
      })}
      <span className="sr-only" aria-live="polite">
        {tabs[activeIndex]?.label}
      </span>
    </div>
  )
}
