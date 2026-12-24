export type ProposalKind = 'mail' | 'unsub' | 'reply' | 'social' | 'youtube' | 'music'
export type ActionId = 'approve' | 'ignore' | 'reapprove' | 'retry'
export type ActionTone = 'primary' | 'secondary'

export type ActionDef = {
  id: ActionId
  label: string
  tone: ActionTone
  /** false = il backend non espone l'operazione per questo tipo di elemento. */
  supported: boolean
  hint?: string
}

/** Il backend espone `reapprove` e `retry` per le proposte social e YouTube (internal_api). */
export const RETRY_SUPPORTED = true
export const REAPPROVE_SUPPORTED = true

const RETRY_STATES = new Set(['error', 'failed', 'partial', 'applied_with_errors'])
const REAPPROVE_STATES = new Set(['ignored', 'discarded', 'rejected', 'error', 'failed', 'partial', 'applied_with_errors'])

/** Solo le proposte social/YouTube hanno gli endpoint di ri-approvazione e retry. */
function canRequeue(kind: ProposalKind): boolean {
  return kind === 'social' || kind === 'youtube'
}

/**
 * L'approvazione di una mail cambia solo lo stato: l'invio lo fa il job
 * successivo. L'etichetta dice questo, non promette un invio immediato.
 */
export function approveLabel(kind: ProposalKind): string {
  if (kind === 'mail') return 'Approva (invio al prossimo job)'
  if (kind === 'unsub') return 'Approva'
  if (kind === 'music') return 'Approva e genera'
  return 'Approva'
}

/**
 * Matrice azioni per stato: ogni stato ammette solo le azioni previste dal mockup.
 * "Rimanda in approvazione" non compare su pubblicate/inviate.
 */
export function proposalActions(status: string | null | undefined, kind: ProposalKind): ActionDef[] {
  if (kind === 'reply') return []
  const s = String(status || 'pending').trim().toLowerCase()
  const actions: ActionDef[] = []

  if (s === 'pending') {
    actions.push({ id: 'approve', label: approveLabel(kind), tone: 'primary', supported: true })
    // Etichetta unica: lo stato backend è `ignored` per mail, social, YouTube e musica.
    actions.push({ id: 'ignore', label: 'Ignora', tone: 'secondary', supported: true })
    return actions
  }

  if (canRequeue(kind) && RETRY_STATES.has(s)) {
    actions.push({
      id: 'retry',
      label: 'Riprova pubblicazione',
      tone: 'primary',
      supported: RETRY_SUPPORTED,
      hint: 'Riprova solo le piattaforme non riuscite.',
    })
  }

  if (canRequeue(kind) && REAPPROVE_STATES.has(s)) {
    actions.push({
      id: 'reapprove',
      label: 'Rimanda in approvazione',
      tone: 'secondary',
      supported: REAPPROVE_SUPPORTED,
    })
  }

  return actions
}
