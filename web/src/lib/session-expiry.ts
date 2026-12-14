/**
 * Sessione scaduta durante un'azione.
 * Il dialogo di re-login vive in Shell, cosi la pagina (bozza, selezione, esiti)
 * non viene smontata e l'utente riprende dallo stesso punto.
 */
export const SESSION_EXPIRED_EVENT = 'mc:session-expired'

/** Vero per le risposte 401 del middleware o delle API GUI. */
export function isUnauthorized(error?: string | null): boolean {
  const code = String(error || '').split(':')[0].trim().toLowerCase()
  return code === 'unauthorized' || code === 'http_401'
}

/** Segnala a Shell di aprire il dialogo di accesso, senza cambiare pagina. */
export function notifySessionExpired(): void {
  if (typeof window !== 'undefined') window.dispatchEvent(new Event(SESSION_EXPIRED_EVENT))
}
