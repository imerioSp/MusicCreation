/**
 * Data e ora leggibili in italiano. Un valore assente resta vuoto e un valore
 * non parsabile viene mostrato com’è, mai come «Invalid Date».
 */
export function formatDateTime(value?: string | number | null): string {
  if (value === null || value === undefined || value === '') return ''
  const date = typeof value === 'number' ? new Date(value < 1e12 ? value * 1000 : value) : new Date(String(value))
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('it-IT')
}

/** Solo la data (senza ora), per elenchi compatti. */
export function formatDate(value?: string | number | null): string {
  if (value === null || value === undefined || value === '') return ''
  const date = typeof value === 'number' ? new Date(value < 1e12 ? value * 1000 : value) : new Date(String(value))
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleDateString('it-IT')
}
