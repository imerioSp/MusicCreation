'use client'
import { proposalActions, type ProposalKind } from '@/lib/actions'
import { platformOutcomes, retryPlatforms } from '@/lib/platforms'
import { itemPreview, itemTitle } from '@/lib/preview'
import { PlatformStatusList } from './PlatformStatusList'
import { SafeAction, type SafeActionResult } from './SafeAction'
import { StatusBadge } from './StatusBadge'

export type ProposalAction = 'approve' | 'ignore' | 'reapprove' | 'retry'

export function ActionPreview({ item, kind, action }: { item: any; kind: ProposalKind; action: 'approve' | 'ignore' }) {
  const text = itemPreview(item)
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-slate-200">{itemTitle(item)}</span>
        <StatusBadge status={item?.status} />
      </div>
      {kind === 'mail' && <div className="text-xs text-slate-400">Destinatario: {String(item?.to_email || item?.from || 'non indicato')}</div>}
      {text && <div className="max-h-40 overflow-auto whitespace-pre-wrap rounded-lg border border-slate-800 bg-slate-900/60 p-2 text-xs text-slate-300">{text}</div>}
      <PlatformStatusList item={item} />
      {action === 'approve' && kind === 'mail' && (
        <p className="text-xs text-slate-400">Qui approvi soltanto: l’invio effettivo avviene nel prossimo job.</p>
      )}
      {action === 'ignore' && <p className="text-xs text-slate-400">L’elemento verrà archiviato come ignorato o rifiutato.</p>}
    </div>
  )
}

function RetryPreview({ item }: { item: any }) {
  const failed = platformOutcomes(item).filter((o) => o.state === 'error')
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-slate-200">{itemTitle(item)}</span>
        <StatusBadge status={item?.status} />
      </div>
      {failed.length > 0 ? (
        <>
          <p>Verrà richiesta una nuova pubblicazione solo per le piattaforme non riuscite:</p>
          <ul className="list-disc space-y-1 pl-5">
            {failed.map((f) => (
              <li key={f.platform}>
                <span className="font-medium">{f.label}</span>
                {f.detail && <span className="block break-words text-xs text-slate-400">{f.detail}</span>}
              </li>
            ))}
          </ul>
          <p className="text-xs text-slate-400">Le piattaforme già riuscite non verranno ripetute.</p>
        </>
      ) : (
        <p className="text-xs text-slate-400">Nessun esito per piattaforma disponibile: il backend riproverà solo le parti mancanti.</p>
      )}
    </div>
  )
}

function ReapprovePreview({ item, note }: { item: any; note?: string }) {
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-slate-200">{itemTitle(item)}</span>
        <StatusBadge status={item?.status} />
      </div>
      <p>La proposta torna <strong>In attesa</strong> e rientra nella coda di approvazione.</p>
      {note && <p className="rounded-md border border-slate-700 bg-slate-900 p-2 text-xs">Nota: {note}</p>}
      <p className="text-xs text-slate-400">Non viene pubblicata adesso: dovrai approvarla di nuovo.</p>
    </div>
  )
}

type ActionBarProps = {
  item: any
  kind: ProposalKind
  onRun: (action: ProposalAction, platforms?: string[], note?: string) => Promise<SafeActionResult>
  onDone?: (result: SafeActionResult) => void
  /** Nota facoltativa per «Rimanda in approvazione». */
  note?: string
}

/** Matrice azioni per stato + azioni sicure (anteprima, conferma, in corso, esito, riprova). */
export function ActionBar({ item, kind, onRun, onDone, note }: ActionBarProps) {
  const actions = proposalActions(item?.status, kind)
  if (actions.length === 0) return <p className="text-xs text-slate-400">Nessuna azione disponibile per questo stato.</p>
  const outcomes = platformOutcomes(item)
  const failedPlatforms = retryPlatforms(outcomes)
  return (
    <div className="flex flex-wrap items-center gap-2">
      {actions.map((a) => {
        if (!a.supported) {
          return (
            <button key={a.id} type="button" className="btn-secondary" disabled title={a.hint}>
              {a.label}
              {a.hint && <span className="sr-only">: {a.hint}</span>}
            </button>
          )
        }
        if (a.id === 'approve' || a.id === 'ignore') {
          return (
            <SafeAction
              key={a.id}
              label={a.label}
              confirmTitle={a.id === 'approve' ? (kind === 'mail' ? 'Approva risposta' : 'Conferma approvazione') : 'Conferma rifiuto'}
              confirmLabel={a.id === 'approve' ? a.label : 'Conferma'}
              variant={a.tone === 'primary' ? 'primary' : 'secondary'}
              preview={<ActionPreview item={item} kind={kind} action={a.id} />}
              onRun={() => onRun(a.id)}
              onDone={onDone}
            />
          )
        }
        if (a.id === 'retry') {
          if (outcomes.length > 0 && failedPlatforms.length === 0) {
            return (
              <button key={a.id} type="button" className="btn-secondary" disabled title="Tutte le piattaforme sono già riuscite.">
                {a.label}
                <span className="sr-only">: tutte le piattaforme sono già riuscite.</span>
              </button>
            )
          }
          return (
            <SafeAction
              key={a.id}
              label={a.label}
              confirmTitle="Riprova pubblicazione"
              confirmLabel="Riprova"
              preview={<RetryPreview item={item} />}
              onRun={() => onRun('retry', failedPlatforms.length > 0 ? failedPlatforms : undefined)}
              onDone={onDone}
            />
          )
        }
        return (
          <SafeAction
            key={a.id}
            label={a.label}
            confirmTitle="Rimanda in approvazione"
            confirmLabel="Rimanda"
            variant="secondary"
            preview={<ReapprovePreview item={item} note={note} />}
            onRun={() => onRun('reapprove', undefined, note)}
            onDone={onDone}
          />
        )
      })}
    </div>
  )
}
