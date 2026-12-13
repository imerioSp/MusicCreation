/**
 * Guardie per risposte async fuori ordine.
 * `nextToken` marca una richiesta come la più recente; `isCurrentToken`
 * dice se la risposta arrivata appartiene ancora all'ultima richiesta.
 */
export type RequestToken = { current: number }

export function nextToken(ref: RequestToken): number {
  ref.current += 1
  return ref.current
}

export function isCurrentToken(ref: RequestToken, token: number): boolean {
  return token === ref.current
}

/** Vero solo se la risposta riguarda ancora l'elemento selezionato. */
export function isSameSelection(
  requestedId: string | number | null | undefined,
  currentId: string | number | null | undefined,
): boolean {
  if (requestedId == null || currentId == null) return false
  return String(requestedId) === String(currentId)
}
