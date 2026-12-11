'use client'
import { proposalActions, type ProposalKind } from '@/lib/actions'
import { humanError } from '@/lib/errors'
import { itemPreview, itemTitle } from '@/lib/preview'
import { PlatformStatusList } from './PlatformStatusList'
import { SafeAction, type SafeActionResult } from './SafeAction'
import { StatusBadge } from './StatusBadge'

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

type ActionBarProps = {
  item: any
  kind: ProposalKind
  onRun: (action: 'approve' | 'ignore') => Promise<SafeActionResult>
  onDone?: (result: SafeActionResult) => void
}

/** Matrice azioni per stato + azioni sicure (anteprima, conferma, in corso, esito, riprova). */
export function ActionBar({ item, kind, onRun, onDone }: ActionBarProps) {
  const actions = proposalActions(item?.status, kind)
  if (actions.length === 0) return <p className="text-xs text-slate-400">Nessuna azione disponibile per questo stato.</p>
  return (
    <div className="flex flex-wrap items-center gap-2">
      {actions.map((a) => {
        if (!a.supported && (a.id === 'retry' || a.id === 'reapprove')) {
          return (
            <button key={a.id} type="button" className="btn-secondary" disabled title={a.hint}>
              {a.label}
              <span className="sr-only">: {a.hint}</span>
            </button>
          )
        }
        if (a.id !== 'approve' && a.id !== 'ignore') return null
        return (
          <SafeAction
            key={a.id}
            label={a.label}
            confirmTitle={a.id === 'approve' ? (kind === 'mail' ? 'Approva risposta' : 'Conferma approvazione') : 'Conferma rifiuto'}
            confirmLabel={a.id === 'approve' ? a.label : 'Conferma'}
            variant={a.tone === 'primary' ? 'primary' : 'secondary'}
            preview={<ActionPreview item={item} kind={kind} action={a.id} />}
            onRun={() => onRun(a.id as 'approve' | 'ignore')}
            onDone={onDone}
          />
        )
      })}
    </div>
  )
}

export function actionErrorText(error?: string): string {
  return humanError(error).message
}
