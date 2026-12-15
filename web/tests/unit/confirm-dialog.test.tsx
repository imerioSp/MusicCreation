// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { ConfirmDialog } from '@/components/ConfirmDialog'

function renderDialog(props: Partial<React.ComponentProps<typeof ConfirmDialog>> = {}) {
  const onConfirm = vi.fn()
  const onCancel = vi.fn()
  const view = render(
    <ConfirmDialog open title="Eliminare la bozza?" confirmLabel="Elimina" onConfirm={onConfirm} onCancel={onCancel} {...props}>
      <p>Questa azione non si può annullare.</p>
    </ConfirmDialog>,
  )
  return { ...view, onConfirm, onCancel }
}

describe('ConfirmDialog', () => {
  it('chiuso non renderizza nulla', () => {
    renderDialog({ open: false })
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('aperto espone titolo, contenuto e bottoni e porta il focus su Annulla', () => {
    renderDialog()
    const dialog = screen.getByRole('dialog', { name: 'Eliminare la bozza?' })
    expect(dialog.getAttribute('aria-modal')).toBe('true')
    expect(screen.getByText('Questa azione non si può annullare.')).toBeTruthy()
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Annulla' }))
  })

  it('Esc e Annulla chiudono senza confermare', () => {
    const { onCancel, onConfirm } = renderDialog()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onCancel).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: 'Annulla' }))
    expect(onCancel).toHaveBeenCalledTimes(2)
    expect(onConfirm).not.toHaveBeenCalled()
  })

  it('conferma richiama onConfirm una sola volta', () => {
    const { onConfirm } = renderDialog()
    fireEvent.click(screen.getByRole('button', { name: 'Elimina' }))
    expect(onConfirm).toHaveBeenCalledTimes(1)
  })

  it('durante l’invio blocca solo la conferma: Annulla e Esc restano attivi', () => {
    const { onCancel } = renderDialog({ pending: true })
    const dialog = screen.getByRole('dialog')
    const [cancel, confirm] = within(dialog).getAllByRole('button')

    expect(confirm.textContent).toBe('Invio…')
    expect(confirm.getAttribute('aria-busy')).toBe('true')
    expect((confirm as HTMLButtonElement).disabled).toBe(true)
    expect((cancel as HTMLButtonElement).disabled).toBe(false)

    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onCancel).toHaveBeenCalledTimes(1)
  })

  it('mostra l’errore in un alert accessibile', () => {
    renderDialog({ error: 'Il servizio non ha risposto.' })
    expect(screen.getByRole('alert').textContent).toContain('Il servizio non ha risposto.')
  })

  it('il Tab resta intrappolato nel dialogo', () => {
    renderDialog()
    const cancel = screen.getByRole('button', { name: 'Annulla' })
    const confirm = screen.getByRole('button', { name: 'Elimina' })

    confirm.focus()
    fireEvent.keyDown(document, { key: 'Tab' })
    expect(document.activeElement).toBe(cancel)

    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true })
    expect(document.activeElement).toBe(confirm)
  })
})
