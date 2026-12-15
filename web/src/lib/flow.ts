import type { ProposalKind } from './actions'

export type FlowPhase = 'creation' | 'proposal' | 'release' | 'publication'

export type FlowLink = {
  phase: FlowPhase
  href: string
  label: string
  /** Perché vale la pena aprire la pagina. */
  hint: string
}

/**
 * Le quattro fasi del ciclo MusicCreation e la pagina che le mostra:
 * creazione (Musica) → proposta (Proposte) → release (Release) → pubblicazione.
 */
const FLOW: Record<FlowPhase, FlowLink> = {
  creation: { phase: 'creation', href: '/music', label: 'Apri Musica', hint: 'Genera o approva un brano.' },
  proposal: { phase: 'proposal', href: '/proposals', label: 'Continua in Proposte', hint: 'Approva, ignora o rimanda la proposta.' },
  release: { phase: 'release', href: '/releases', label: 'Apri le Release', hint: 'Lancia la release quando il brano è pronto.' },
  publication: { phase: 'publication', href: '/youtube', label: 'Segui la pubblicazione', hint: 'Controlla YouTube e gli esiti social.' },
}

export function flowLink(phase: FlowPhase): FlowLink {
  return FLOW[phase]
}

/**
 * Dove seguire una proposta dopo l'azione, in base alla sorgente:
 * la musica arriva alla release, YouTube e social alla pubblicazione,
 * la posta resta nella sua coda.
 */
export function proposalFollowUp(kind: ProposalKind): FlowLink {
  if (kind === 'music') return FLOW.release
  if (kind === 'youtube') return FLOW.publication
  if (kind === 'social') return { ...FLOW.publication, href: '/social', label: 'Apri Social', hint: 'Controlla gli esiti per piattaforma.' }
  if (kind === 'reply') return { ...FLOW.proposal, href: '/comments', label: 'Apri Commenti', hint: 'Le risposte si gestiscono nell’inbox commenti.' }
  return { ...FLOW.proposal, href: '/mail', label: 'Apri Mail', hint: 'La posta pending resta qui.' }
}
