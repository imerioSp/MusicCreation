import { describe, expect, it } from 'vitest'
import { formatDate, formatDateTime } from '@/lib/format'

describe('formatDateTime', () => {
  it('mostra una data ISO in formato italiano, non grezzo', () => {
    const text = formatDateTime('2026-12-15T09:30:00.000Z')
    expect(text).not.toContain('T')
    expect(text).toMatch(/2026/)
    expect(text).toMatch(/:/)
  })

  it('accetta timestamp numerici in secondi e millisecondi', () => {
    expect(formatDateTime(1795801837)).toMatch(/2026|2025/)
    expect(formatDateTime(1795801837000)).toBe(formatDateTime(1795801837))
  })

  it('lascia vuoto il nulla e mostra com’è un valore non valido', () => {
    expect(formatDateTime(null)).toBe('')
    expect(formatDateTime('')).toBe('')
    expect(formatDateTime('non-una-data')).toBe('non-una-data')
  })
})

describe('formatDate', () => {
  it('tiene solo il giorno, senza ora', () => {
    const text = formatDate('2026-12-15T09:30:00.000Z')
    expect(text).toMatch(/2026/)
    expect(text).not.toMatch(/:/)
  })
})
