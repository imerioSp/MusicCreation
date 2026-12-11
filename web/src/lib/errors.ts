/** Traduce un codice errore tecnico in una frase leggibile, con il codice in dettaglio. */
export function humanError(error?: string | null): { message: string; detail?: string } {
  const raw = String(error || '').trim()
  if (!raw) return { message: 'Azione non riuscita. Riprova.' }
  const code = raw.split(':')[0].trim().toLowerCase()
  if (code === 'unauthorized' || code === 'http_401') return { message: 'Sessione scaduta: ricarica la pagina e accedi di nuovo.' }
  if (code === 'upstream_timeout' || code === 'timeout') return { message: 'Il servizio ha impiegato troppo tempo. Riprova.' }
  if (code === 'upstream_unreachable' || code === 'upstream_error' || code === 'http_502') return { message: 'Il servizio non ha risposto. Riprova tra poco.' }
  if (code === 'not_found' || code === 'http_404') return { message: 'Elemento non trovato: forse è già stato gestito.' }
  if (code === 'invalid_json') return { message: 'Risposta non valida dal servizio. Riprova.' }
  if (code === 'already') return { message: 'Elemento già gestito: nessuna nuova azione.' }
  return { message: 'Azione non riuscita. Riprova.', detail: raw }
}
