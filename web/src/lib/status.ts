export type StatusTone = 'pending' | 'ok' | 'error' | 'info' | 'neutral'
export type StatusInfo = { label: string; tone: StatusTone; icon: string; detail?: string }

const MAP: Record<string, StatusInfo> = {
  pending: { label: 'In attesa', tone: 'pending', icon: '◔' },
  proposed: { label: 'Proposta', tone: 'pending', icon: '◔' },
  approved: { label: 'Approvata', tone: 'info', icon: '✓' },
  approved_meta: { label: 'Approvata (testo)', tone: 'info', icon: '✓' },
  approved_all: { label: 'Approvata', tone: 'info', icon: '✓' },
  approved_batch: { label: 'Approvata', tone: 'info', icon: '✓' },
  approved_batch_meta: { label: 'Approvata (testo)', tone: 'info', icon: '✓' },
  approved_copy_sent: { label: 'Approvata · copia inviata', tone: 'info', icon: '✓' },
  applied: { label: 'Pubblicata', tone: 'ok', icon: '✓✓' },
  applied_all: { label: 'Pubblicata', tone: 'ok', icon: '✓✓' },
  applied_meta: { label: 'Pubblicata (testo)', tone: 'ok', icon: '✓✓' },
  applied_thumb: { label: 'Pubblicata (copertina)', tone: 'ok', icon: '✓✓' },
  applied_with_errors: { label: 'Parziale', tone: 'pending', icon: '◐' },
  partial: { label: 'Parziale', tone: 'pending', icon: '◐' },
  sent: { label: 'Inviata', tone: 'ok', icon: '✓✓' },
  // Etichetta unica per l'azione «Ignora»: il backend usa ignored, discarded o rejected.
  ignored: { label: 'Ignorata', tone: 'neutral', icon: '⊘' },
  discarded: { label: 'Ignorata', tone: 'neutral', icon: '⊘' },
  rejected: { label: 'Ignorata', tone: 'neutral', icon: '⊘' },
  skipped: { label: 'Saltata', tone: 'neutral', icon: '⊘' },
  spam: { label: 'Spam', tone: 'neutral', icon: '⛊' },
  draft: { label: 'Bozza', tone: 'info', icon: '✎' },
  error: { label: 'Errore', tone: 'error', icon: '■' },
  failed: { label: 'Errore', tone: 'error', icon: '■' },
  // Stati dei job GitHub Actions.
  success: { label: 'Completato', tone: 'ok', icon: '✓' },
  completed: { label: 'Completato', tone: 'ok', icon: '✓' },
  failure: { label: 'Errore', tone: 'error', icon: '■' },
  cancelled: { label: 'Annullato', tone: 'neutral', icon: '⊘' },
  in_progress: { label: 'In corso', tone: 'pending', icon: '◔' },
  queued: { label: 'In coda', tone: 'neutral', icon: '◷' },
  // Stati di abbonamenti/canali.
  active: { label: 'Attivo', tone: 'ok', icon: '✓' },
  inactive: { label: 'Inattivo', tone: 'neutral', icon: '⊘' },
  paused: { label: 'In pausa', tone: 'pending', icon: '⏸' },
  // Metadati video (Notion, IME-9): Stato Pubblicazione e Stato Monetizzazione.
  bozza: { label: 'Bozza', tone: 'info', icon: '✎' },
  proposto: { label: 'Proposto', tone: 'pending', icon: '◔' },
  approvato: { label: 'Approvato', tone: 'info', icon: '✓' },
  programmato: { label: 'Programmato', tone: 'info', icon: '◷' },
  pubblicato: { label: 'Pubblicato', tone: 'ok', icon: '✓✓' },
  fallito: { label: 'Fallito', tone: 'error', icon: '■' },
  attiva: { label: 'Monetizzazione attiva', tone: 'ok', icon: '✓' },
  disattivata: { label: 'Monetizzazione disattivata', tone: 'neutral', icon: '⊘' },
  'da verificare': { label: 'Monetizzazione da verificare', tone: 'pending', icon: '◔' },
}

/** Traduce uno stato tecnico in etichetta, tono e icona. Il codice grezzo vive solo in `detail`. */
export function statusInfo(status?: string | null): StatusInfo {
  const key = String(status || 'pending').trim().toLowerCase()
  const direct = MAP[key]
  if (direct) return direct
  if (key.startsWith('applied')) return { label: 'Pubblicata', tone: 'ok', icon: '✓✓' }
  if (key.startsWith('approved')) return { label: 'Approvata', tone: 'info', icon: '✓' }
  if (key.includes('error') || key.includes('failed')) return { label: 'Errore', tone: 'error', icon: '■' }
  if (key.includes('partial')) return { label: 'Parziale', tone: 'pending', icon: '◐' }
  return { label: 'Stato sconosciuto', tone: 'neutral', icon: '•', detail: key }
}

/** Stati che indicano un lavoro ancora in corso (job avviato o invio in corso). */
export function isInProgressStatus(status?: string | null): boolean {
  const key = String(status || '').trim().toLowerCase()
  return key === 'in_progress' || key === 'queued' || key === 'running' || key === 'dispatching'
}

const TONE_CLASS: Record<StatusTone, string> = {
  pending: 'badge-pending',
  ok: 'badge-ok',
  error: 'badge-error',
  info: 'badge-info',
  neutral: 'badge-neutral',
}

export function statusBadgeClass(status?: string | null): string {
  return TONE_CLASS[statusInfo(status).tone]
}

export type ProposalStepState = 'done' | 'now' | 'todo' | 'error' | 'partial'
export type ProposalStep = { id: string; label: string; state: ProposalStepState; icon: string }

/**
 * Stepper del dettaglio proposta: In attesa → Approvata → Pubblicata,
 * con le varianti Errore e Parziale sull'ultimo passo.
 * Gli stati chiusi (ignorata, rifiutata, spam) non hanno uno stepper di pubblicazione.
 */
export function proposalSteps(status?: string | null): ProposalStep[] {
  const key = String(status || 'pending').trim().toLowerCase()
  const base = (states: ProposalStepState[], label = 'Pubblicata'): ProposalStep[] => [
    { id: 'pending', label: 'In attesa', state: states[0] ?? 'todo', icon: states[0] === 'done' ? '✓' : '1' },
    { id: 'approved', label: 'Approvata', state: states[1] ?? 'todo', icon: states[1] === 'done' ? '✓' : '2' },
    { id: 'published', label, state: states[2] ?? 'todo', icon: states[2] === 'done' ? '✓' : states[2] === 'error' ? '!' : states[2] === 'partial' ? '◐' : '3' },
  ]

  if (['ignored', 'discarded', 'rejected', 'spam', 'skipped'].includes(key)) return []
  // `applied_with_errors` contiene «error» ma è uno stato Parziale: va controllato prima.
  if (key.includes('partial') || key === 'applied_with_errors') return base(['done', 'done', 'partial'], 'Parziale')
  if (key.includes('error') || key.includes('failed')) return base(['done', 'done', 'error'], 'Errore in pubblicazione')
  if (key.startsWith('applied') || key === 'sent') return base(['done', 'done', 'done'])
  if (key.startsWith('approved')) return base(['done', 'now', 'todo'])
  return base(['now', 'todo', 'todo'])
}
