/** Traduce un codice errore tecnico in una frase leggibile, con il codice in dettaglio. */
export function humanError(error?: string | null): { message: string; detail?: string } {
  const raw = String(error || '').trim()
  if (!raw) return { message: 'Azione non riuscita. Riprova.' }
  const code = raw.split(':')[0].trim().toLowerCase()
  const result = (message: string) => ({ message, detail: raw })
  if (code === 'unauthorized' || code === 'http_401') return result('Sessione scaduta: accedi di nuovo per continuare.')
  if (code === 'config_error') return result(`Configurazione mancante: ${raw.split(':')[1]?.trim() || 'una variabile d’ambiente'} non è impostato. Contatta chi gestisce il server.`)
  if (code === 'notion_not_configured') return result('Notion non è configurato su questo server.')
  if (code === 'upstream_timeout' || code === 'timeout') return result('Il servizio ha impiegato troppo tempo. Riprova.')
  if (code === 'upstream_unreachable' || code === 'upstream_error' || code === 'http_502') return result('Il servizio non ha risposto. Riprova tra poco.')
  if (code === 'not_found' || code === 'http_404') return result('Elemento non trovato: forse è già stato gestito.')
  if (code === 'invalid_json') return result('Risposta non valida dal servizio. Riprova.')
  if (code === 'invalid_tone') return result('Tono non valido: scegli un tono tra quelli disponibili.')
  if (code === 'no_candidates') return result('Nessuna piattaforma da riprovare: risultano tutte già pubblicate o un invio è già in corso.')
  if (code === 'dispatch_failed') return result('Invio non partito: il servizio di pubblicazione ha rifiutato la richiesta. Lo stato è stato ripristinato, puoi riprovare.')
  if (code === 'dispatch_failed_state_pending') return result('Invio non partito e stato non ripristinato: attendi qualche minuto prima di riprovare.')
  if (code === 'already') return result('Elemento già gestito: nessuna nuova azione.')
  return result('Azione non riuscita. Riprova.')
}
