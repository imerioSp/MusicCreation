export type ProposalKind = 'mail' | 'unsub' | 'reply' | 'social' | 'youtube' | 'music'
export type ActionId = 'approve' | 'ignore' | 'reapprove' | 'retry'
export type ActionTone = 'primary' | 'secondary'

export type ActionDef = {
  id: ActionId
  label: string
  tone: ActionTone
  /** false = il backend non espone ancora l'operazione: il bottone resta disabilitato con una spiegazione. */
  supported: boolean
  hint?: string
}

export const RETRY_SUPPORTED = false
export const REAPPROVE_SUPPORTED = false

const RETRY_STATES = new Set(['error', 'failed', 'partial', 'applied_with_errors'])
const REAPPROVE_STATES = new Set(['ignored', 'discarded', 'rejected', 'error', 'failed', 'partial', 'applied_with_errors'])

export function approveLabel(kind: ProposalKind): string {
  if (kind === 'mail') return 'Approva risposta'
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
    actions.push({ id: 'ignore', label: kind === 'mail' || kind === 'unsub' ? 'Rifiuta' : 'Ignora', tone: 'secondary', supported: true })
    return actions
  }

  if (RETRY_STATES.has(s)) {
    actions.push({
      id: 'retry',
      label: 'Riprova pubblicazione',
      tone: 'primary',
      supported: RETRY_SUPPORTED,
      hint: 'Serve il supporto backend per riprovare solo le piattaforme mancanti.',
    })
  }

  if (REAPPROVE_STATES.has(s)) {
    actions.push({
      id: 'reapprove',
      label: 'Rimanda in approvazione',
      tone: 'secondary',
      supported: REAPPROVE_SUPPORTED,
      hint: 'Serve l’endpoint backend di ri-approvazione.',
    })
  }

  return actions
}
