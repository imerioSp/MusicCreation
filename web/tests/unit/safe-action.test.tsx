// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { SafeAction } from '@/components/SafeAction'
import { SESSION_EXPIRED_EVENT } from '@/lib/session-expiry'

function renderAction(onRun: () => Promise<{ ok: boolean; error?: string }>, onDone = vi.fn()) {
  render(
    <SafeAction
      label="Approva"
      confirmTitle="Confermi l'approvazione?"
      preview={<p>Anteprima del brano</p>}
      onRun={onRun}
      onDone={onDone}
    />,
  )
  return { onDone }
}

describe('SafeAction', () => {
  it('non esegue nulla al primo click: apre la conferma con anteprima', async () => {
    const onRun = vi.fn().mockResolvedValue({ ok: true })
    renderAction(onRun)

    expect(onRun).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Approva' }))

    const dialog = await screen.findByRole('dialog', { name: "Confermi l'approvazione?" })
    expect(within(dialog).getByText('Anteprima del brano')).toBeTruthy()
    expect(onRun).not.toHaveBeenCalled()
  })

  it('alla conferma esegue onRun, segnala il risultato e chiude il dialogo', async () => {
    const onRun = vi.fn().mockResolvedValue({ ok: true })
    const { onDone } = renderAction(onRun)
    fireEvent.click(screen.getByRole('button', { name: 'Approva' }))
    const dialog = await screen.findByRole('dialog')

    fireEvent.click(within(dialog).getByRole('button', { name: 'Approva' }))

    await waitFor(() => expect(onRun).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(onDone).toHaveBeenCalledWith({ ok: true })
  })

  it("su errore resta aperto, mostra il messaggio leggibile e il bottone diventa Riprova", async () => {
    const onRun = vi.fn().mockResolvedValue({ ok: false, error: 'upstream_timeout' })
    const { onDone } = renderAction(onRun)
    fireEvent.click(screen.getByRole('button', { name: 'Approva' }))
    const dialog = await screen.findByRole('dialog')

    fireEvent.click(within(dialog).getByRole('button', { name: 'Approva' }))

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('troppo tempo')
    expect(within(dialog).getByRole('button', { name: 'Riprova' })).toBeTruthy()
    expect(screen.queryByRole('dialog')).toBeTruthy()
    expect(onDone).toHaveBeenCalledWith({ ok: false, error: 'upstream_timeout' })
  })

  it('se onRun lancia un’eccezione il dialogo non resta bloccato su Invio…', async () => {
    const onRun = vi.fn().mockRejectedValue(new Error('upstream_error'))
    const { onDone } = renderAction(onRun)
    fireEvent.click(screen.getByRole('button', { name: 'Approva' }))
    const dialog = await screen.findByRole('dialog')

    fireEvent.click(within(dialog).getByRole('button', { name: 'Approva' }))

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('non ha risposto')
    const retry = within(dialog).getByRole('button', { name: 'Riprova' })
    expect((retry as HTMLButtonElement).disabled).toBe(false)
    expect(onDone).not.toHaveBeenCalled()
  })

  it('su 401 chiude la conferma e segnala la sessione scaduta senza perdere la pagina', async () => {
    const expired = vi.fn()
    window.addEventListener(SESSION_EXPIRED_EVENT, expired)
    const onRun = vi.fn().mockResolvedValue({ ok: false, error: 'unauthorized' })
    renderAction(onRun)
    fireEvent.click(screen.getByRole('button', { name: 'Approva' }))
    const dialog = await screen.findByRole('dialog')

    fireEvent.click(within(dialog).getByRole('button', { name: 'Approva' }))

    await waitFor(() => expect(expired).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    window.removeEventListener(SESSION_EXPIRED_EVENT, expired)
  })

  it('riaprendo dopo un errore mostra di nuovo il testo di conferma pulito', async () => {
    const onRun = vi.fn().mockResolvedValueOnce({ ok: false, error: 'upstream_error' }).mockResolvedValueOnce({ ok: true })
    renderAction(onRun)
    fireEvent.click(screen.getByRole('button', { name: 'Approva' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approva' }))
    await screen.findByRole('alert')

    fireEvent.click(screen.getByRole('button', { name: 'Annulla' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    fireEvent.click(screen.getByRole('button', { name: 'Approva' }))

    const reopened = await screen.findByRole('dialog')
    expect(within(reopened).queryByRole('alert')).toBeNull()
    expect(within(reopened).getByRole('button', { name: 'Approva' })).toBeTruthy()
  })
})
