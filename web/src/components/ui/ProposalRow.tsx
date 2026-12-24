import { channelLabel } from '@/lib/channels'
import { StatusBadge } from '@/components/StatusBadge'
import { IconButton } from './Button'
import { PlatformBadge } from './PlatformBadge'

export type ProposalRowData = {
  id: string
  title: string
  type?: string
  channel?: string
  platform?: string
  status?: string
  date?: string
  archived?: boolean
}

export type ProposalRowProps = {
  proposal: ProposalRowData
  onOpen?: (id: string) => void
  onMenu?: (id: string) => void
  selected?: boolean
}

/**
 * Proposta: card sotto 900 px, riga a griglia sopra. L'archivio è un badge
 * testuale, non opacità. Il menu di riga ha un nome che include il titolo.
 */
export function ProposalRow({ proposal, onOpen, onMenu, selected = false }: ProposalRowProps) {
  const meta = [proposal.type, channelLabel(proposal.channel), proposal.date].filter(Boolean).join(' · ')
  return (
    <article
      aria-label={proposal.title}
      className={`rounded-lg border bg-mc-surface p-3 ${selected ? 'border-mc-brand' : 'border-mc-border'} min-[900px]:grid min-[900px]:grid-cols-[minmax(0,2.4fr)_1fr_1fr_auto_auto] min-[900px]:items-center min-[900px]:gap-3`}
    >
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => onOpen?.(proposal.id)}
            className="min-w-0 truncate text-left font-medium text-mc-text hover:underline"
          >
            {proposal.title}
          </button>
          {proposal.archived && <span className="badge badge-neutral">Archiviata</span>}
        </div>
        <div className="mt-1 text-xs text-mc-text-3 min-[900px]:hidden">{meta}</div>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2 min-[900px]:mt-0">
        {proposal.platform && <PlatformBadge platform={proposal.platform} />}
        <StatusBadge status={proposal.status} />
      </div>
      <div className="hidden text-xs text-mc-text-3 min-[900px]:block">{proposal.type}</div>
      <div className="hidden text-xs text-mc-text-3 min-[900px]:block">{proposal.date}</div>
      <div className="mt-2 flex justify-end min-[900px]:mt-0">
        <IconButton label={`Azioni per ${proposal.title}`} onClick={() => onMenu?.(proposal.id)}>
          ⋯
        </IconButton>
      </div>
    </article>
  )
}
