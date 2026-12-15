import { describe, expect, it } from 'vitest'
import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { Button, IconButton } from '@/components/ui/Button'
import { CommentCard } from '@/components/ui/CommentCard'
import { ConfirmSheet } from '@/components/ui/ConfirmSheet'
import { Drawer } from '@/components/ui/Drawer'
import { EmptyState } from '@/components/ui/EmptyState'
import { ErrorState } from '@/components/ui/ErrorState'
import { FilterBar } from '@/components/ui/FilterBar'
import { KpiCard } from '@/components/ui/KpiCard'
import { Modal } from '@/components/ui/Modal'
import { PlatformBadge } from '@/components/ui/PlatformBadge'
import { PlatformStatusList } from '@/components/PlatformStatusList'
import { ProposalStepper } from '@/components/ProposalStepper'
import { NAV_ITEMS } from '@/components/Sidebar'
import { ProposalRow } from '@/components/ui/ProposalRow'
import { ReplyEditor } from '@/components/ui/ReplyEditor'
import { SkeletonList } from '@/components/ui/Skeleton'
import { Tabs } from '@/components/ui/Tabs'
import { Timeline } from '@/components/ui/Timeline'
import { Toast } from '@/components/ui/Toast'
import { ToneSelector } from '@/components/ui/ToneSelector'
import { statusInfo } from '@/lib/status'

const html = (node: ReactElement) => renderToStaticMarkup(node)
const noop = () => {}

describe('Button', () => {
  it('in loading è disabilitato, annuncia Invio… e nasconde lo spinner', () => {
    const markup = html(<Button loading>Salva</Button>)
    expect(markup).toContain('aria-busy="true"')
    expect(markup).toContain('disabled')
    expect(markup).toContain('Invio…')
    expect(markup).toContain('spinner')
    expect(markup).toContain('aria-hidden="true"')
  })

  it('IconButton espone sempre un nome accessibile', () => {
    const markup = html(<IconButton label="Chiudi menu">×</IconButton>)
    expect(markup).toContain('aria-label="Chiudi menu"')
    expect(markup).toContain('title="Chiudi menu"')
    expect(markup).toContain('btn-icon')
  })
})

describe('Navigazione', () => {
  it('il menu include Mail, Social e YouTube', () => {
    const hrefs = NAV_ITEMS.map(([, href]) => href)
    expect(hrefs).toEqual(expect.arrayContaining(['/mail', '/social', '/youtube']))
  })
})

describe('Badge e KPI', () => {
  it('PlatformBadge mostra icona decorativa + nome', () => {
    const markup = html(<PlatformBadge platform="youtube" />)
    expect(markup).toContain('YouTube')
    expect(markup).toContain('aria-hidden="true"')
  })

  it('PlatformStatusList mostra esito per piattaforma e riepilogo Parziale', () => {
    const markup = html(
      <PlatformStatusList
        item={{ eligible_platforms: ['tiktok', 'instagram'], last_outcomes: { tiktok: 'OK', instagram: 'errore: token' } }}
      />,
    )
    expect(markup).toContain('Parziale (1 di 2)')
    expect(markup).toContain('TikTok')
    expect(markup).toContain('Instagram')
    expect(markup).toContain('Pubblicata')
    expect(markup).toContain('Errore')
    expect(markup).toContain('1 di 2 completate')
  })

  it('ProposalStepper segna il passo corrente e mostra Parziale', () => {
    const markup = html(<ProposalStepper status="partial" />)
    expect(markup).toContain('Stato della proposta')
    expect(markup).toContain('Parziale')
    expect(markup).toContain('aria-current="step"')
    // Lo stato è scritto a parole, non affidato solo al colore.
    expect(markup).toContain('(parziale)')
    expect(markup).toContain('(completato)')
  })

  it('ProposalStepper non compare per una proposta ignorata', () => {
    expect(html(<ProposalStepper status="ignored" />)).toBe('')
  })

  it('KpiCard dice "Non disponibile" invece di un trattino', () => {
    expect(html(<KpiCard label="Da gestire" value={null} />)).toContain('Non disponibile')
    expect(html(<KpiCard label="Da gestire" value={12} />)).toContain('12')
  })

  it('KpiCard in caricamento usa uno skeleton annunciato', () => {
    const markup = html(<KpiCard label="Da gestire" loading />)
    expect(markup).toContain('skeleton')
    expect(markup).not.toContain('Non disponibile')
  })

  it('KpiCard cliccabile in caricamento annuncia «in caricamento», non «non disponibile»', () => {
    const markup = html(<KpiCard label="Mail in attesa" loading onClick={() => {}} />)
    expect(markup).toContain('aria-busy="true"')
    expect(markup).toContain('Mail in attesa: in caricamento')
    expect(markup).not.toContain('non disponibile')
  })
})

describe('Righe e liste', () => {
  it('CommentCard è un bottone con aria-pressed e stato tradotto', () => {
    const markup = html(
      <CommentCard
        comment={{ id: 'c1', author: '@luca', platform: 'tiktok', excerpt: 'Domanda', status: 'pending', unread: true }}
        selected
      />,
    )
    expect(markup).toContain('<button')
    expect(markup).toContain('aria-pressed="true"')
    expect(markup).toContain('In attesa')
    expect(markup).not.toContain('>pending<')
    expect(markup).toContain('Non letto')
  })

  it('ProposalRow: menu con nome del titolo, archivio testuale e card sotto 900px', () => {
    const markup = html(
      <ProposalRow
        proposal={{ id: 'p1', title: 'Neon Nights', status: 'error', platform: 'tiktok', archived: true, date: '10 dic' }}
      />,
    )
    expect(markup).toContain('aria-label="Azioni per Neon Nights"')
    expect(markup).toContain('Archiviata')
    expect(markup).toContain('Errore')
    expect(markup).toContain('min-[900px]:grid')
  })

  it('Timeline è una lista ordinata con eventi e date', () => {
    const markup = html(
      <Timeline
        events={[
          { id: 'e1', title: 'Approvata', actor: 'Imerio', date: '2026-12-13', tone: 'ok' },
          { id: 'e2', title: 'Pubblicata', detail: 'YouTube OK' },
        ]}
      />,
    )
    expect(markup).toContain('<ol')
    expect(markup).toContain('Cronologia')
    expect(markup).toContain('Approvata')
    expect(markup).toContain('2026-12-13')
  })
})

describe('Filtri e tab', () => {
  it('FilterBar espone aria-pressed, azzera filtri e conteggio', () => {
    const markup = html(
      <FilterBar
        chips={[
          { id: 'pending', label: 'Da gestire', count: 3 },
          { id: 'error', label: 'Con errore', count: 1 },
        ]}
        active={['pending']}
        onChange={noop}
        onReset={noop}
        resultCount={3}
      />,
    )
    expect(markup).toContain('aria-pressed="true"')
    expect(markup).toContain('aria-pressed="false"')
    expect(markup).toContain('Azzera filtri')
    expect(markup).toContain('3 risultati')
  })

  it('Tabs usa tablist/tab, aria-selected e roving tabindex', () => {
    const markup = html(
      <Tabs label="Tipo" tabs={[{ id: 'audit', label: 'Audit' }, { id: 'schedule', label: 'Schedule' }]} active="audit" onChange={noop} panelId="panel" />,
    )
    expect(markup).toContain('role="tablist"')
    expect(markup).toContain('role="tab"')
    expect(markup).toContain('aria-selected="true"')
    expect(markup).toContain('aria-selected="false"')
    expect(markup).toContain('aria-controls="panel"')
    expect(markup).toContain('tabindex="0"')
    expect(markup).toContain('tabindex="-1"')
  })

  it('ToneSelector è un radiogroup con legend', () => {
    const markup = html(
      <ToneSelector options={[{ id: 'amichevole', label: 'Amichevole' }]} value="amichevole" onChange={noop} />,
    )
    expect(markup).toContain('<fieldset')
    expect(markup).toContain('<legend')
    expect(markup).toContain('type="radio"')
    expect(markup).toContain('checked=""')
  })

  it('ToneSelector disabilitato blocca i radio durante il salvataggio', () => {
    const markup = html(
      <ToneSelector options={[{ id: 'auto', label: 'Automatico' }]} value="auto" onChange={noop} disabled />,
    )
    expect(markup).toContain('<fieldset')
    expect(markup).toContain('disabled=""')
  })

  it('ReplyEditor associa label e contatore, con azioni e limite', () => {
    const markup = html(
      <ReplyEditor value="Grazie!" onChange={noop} onSaveDraft={noop} onApprove={noop} onIgnore={noop} onSpam={noop} platform="YouTube" />,
    )
    expect(markup).toContain('<textarea')
    expect(markup).toContain('aria-describedby=')
    expect(markup).toContain('7 / 1000 caratteri')
    expect(markup).toContain('Salva bozza')
    expect(markup).toContain('Approva e avvia invio')
    expect(markup).toContain('Segna spam')
    expect(markup).toContain('YouTube')
  })
})

describe('Stati e dialog', () => {
  it('EmptyState distingue il vuoto dall’errore', () => {
    const markup = html(<EmptyState title="Nessun commento" description="Non c’è nulla da gestire." action={<button>Aggiorna</button>} />)
    expect(markup).toContain('Nessun commento')
    expect(markup).toContain('Non c’è nulla da gestire.')
    expect(markup).toContain('Aggiorna')
  })

  it('ErrorState usa role=alert, frase umana e codice in dettaglio', () => {
    const markup = html(<ErrorState error="upstream_timeout" onRetry={noop} />)
    expect(markup).toContain('role="alert"')
    expect(markup).toContain('troppo tempo')
    expect(markup).toContain('upstream_timeout')
    expect(markup).toContain('Riprova')
  })

  it('SkeletonList annuncia il caricamento con aria-busy', () => {
    const markup = html(<SkeletonList rows={2} />)
    expect(markup).toContain('aria-busy="true"')
    expect(markup).toContain('Caricamento in corso')
    expect(markup).toContain('role="status"')
  })

  it('Toast di errore è alert, quello di successo è status', () => {
    expect(html(<Toast tone="error" message="Invio fallito" />)).toContain('role="alert"')
    expect(html(<Toast tone="success" message="Risposta inviata" />)).toContain('role="status"')
  })

  it('ConfirmSheet chiuso non renderizza nulla, aperto è un dialog', () => {
    expect(html(<ConfirmSheet open={false} title="Conferma" summary="Riepilogo" onConfirm={noop} onCancel={noop} />)).toBe('')
    const markup = html(<ConfirmSheet open title="Conferma invio" summary="Rispondi a @luca" consequences="Non annullabile" onConfirm={noop} onCancel={noop} />)
    expect(markup).toContain('role="dialog"')
    expect(markup).toContain('aria-modal="true"')
    expect(markup).toContain('Conferma invio')
    expect(markup).toContain('Annulla')
  })

  it('Drawer chiuso non renderizza nulla, aperto ha titolo e chiusura', () => {
    expect(html(<Drawer open={false} title="Menu" onClose={noop}>contenuto</Drawer>)).toBe('')
    const markup = html(<Drawer open title="Menu" onClose={noop}>contenuto</Drawer>)
    expect(markup).toContain('role="dialog"')
    expect(markup).toContain('Menu')
    expect(markup).toContain('aria-label="Chiudi"')
  })

  it('Modal aperto ha titolo collegato e contenuto', () => {
    const markup = html(<Modal open title="Dettaglio" onClose={noop}>Corpo del dialog</Modal>)
    expect(markup).toContain('aria-labelledby')
    expect(markup).toContain('Dettaglio')
    expect(markup).toContain('Corpo del dialog')
  })
})

describe('mappa stati estesa', () => {
  it('traduce anche gli stati dei job e degli abbonamenti', () => {
    expect(statusInfo('success').label).toBe('Completato')
    expect(statusInfo('failure').tone).toBe('error')
    expect(statusInfo('in_progress').label).toBe('In corso')
    expect(statusInfo('active').label).toBe('Attivo')
  })
})
