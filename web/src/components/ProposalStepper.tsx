import { proposalSteps, type ProposalStepState } from '@/lib/status'

const CIRCLE: Record<ProposalStepState, string> = {
  done: 'border-mc-ok bg-[var(--mc-ok-bg)] text-mc-ok',
  now: 'border-mc-info bg-[var(--mc-info-bg)] text-mc-info',
  todo: 'border-mc-border-strong text-mc-text-3',
  error: 'border-mc-bad bg-[var(--mc-bad-bg)] text-mc-bad',
  partial: 'border-mc-warn bg-[var(--mc-warn-bg)] text-mc-warn',
}

const TEXT: Record<ProposalStepState, string> = {
  done: 'text-mc-ok',
  now: 'font-semibold text-mc-text',
  todo: 'text-mc-text-3',
  error: 'text-mc-bad',
  partial: 'text-mc-warn',
}

/** Lo stato non è affidato solo al colore: ogni passo lo dice anche a parole. */
const STATE_LABEL: Record<ProposalStepState, string> = {
  done: 'completato',
  now: 'in corso',
  todo: 'da fare',
  error: 'errore',
  partial: 'parziale',
}

/** Stepper In attesa → Approvata → Pubblicata con varianti Errore e Parziale. */
export function ProposalStepper({ status }: { status?: string | null }) {
  const steps = proposalSteps(status)
  if (steps.length === 0) return null
  return (
    <ol aria-label="Stato della proposta" className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
      {steps.map((step, index) => (
        <li
          key={step.id}
          className="flex items-center gap-2"
          aria-current={step.state === 'now' || step.state === 'error' || step.state === 'partial' ? 'step' : undefined}
        >
          {index > 0 && <span aria-hidden="true" className="h-px w-6 bg-mc-border-strong" />}
          <span
            aria-hidden="true"
            className={`grid h-6 w-6 place-items-center rounded-full border text-xs ${CIRCLE[step.state]} ${
              step.state === 'now' ? 'ring-2 ring-mc-info ring-offset-2 ring-offset-mc-bg' : ''
            }`}
          >
            {step.icon}
          </span>
          {/* L'etichetta resta un nodo esatto («Parziale»): lo stato extra è un secondo span. */}
          <span className={TEXT[step.state]}>{step.label}</span>
          <span className="sr-only">({STATE_LABEL[step.state]})</span>
        </li>
      ))}
    </ol>
  )
}
