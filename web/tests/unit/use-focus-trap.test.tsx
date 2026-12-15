// @vitest-environment jsdom
import { useRef } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { useFocusTrap } from '@/lib/use-focus-trap'

function Trap({
  open,
  onClose,
  closeOnEsc,
  focusSecond = false,
}: {
  open: boolean
  onClose: () => void
  closeOnEsc?: boolean
  focusSecond?: boolean
}) {
  const ref = useRef<HTMLDivElement | null>(null)
  const second = useRef<HTMLButtonElement | null>(null)
  useFocusTrap(open, ref, onClose, { closeOnEsc, initialFocusRef: focusSecond ? second : undefined })
  if (!open) return null
  return (
    <div ref={ref} tabIndex={-1} data-testid="trap">
      <button type="button">primo</button>
      <button ref={second} type="button">
        secondo
      </button>
    </div>
  )
}

describe('useFocusTrap', () => {
  it('all’apertura porta il focus dentro (o sul ref iniziale) e blocca lo scroll', () => {
    const { unmount } = render(<Trap open onClose={() => {}} />)
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'primo' }))
    expect(document.body.style.overflow).toBe('hidden')
    unmount()
    expect(document.body.style.overflow).toBe('')
  })

  it('rispetta initialFocusRef', () => {
    render(<Trap open onClose={() => {}} focusSecond />)
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'secondo' }))
  })

  it('il Tab cicla in entrambe le direzioni', () => {
    render(<Trap open onClose={() => {}} />)
    const first = screen.getByRole('button', { name: 'primo' })
    const last = screen.getByRole('button', { name: 'secondo' })

    last.focus()
    fireEvent.keyDown(document, { key: 'Tab' })
    expect(document.activeElement).toBe(first)

    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true })
    expect(document.activeElement).toBe(last)
  })

  it('Esc chiude, salvo closeOnEsc=false', () => {
    const onClose = vi.fn()
    const { rerender } = render(<Trap open onClose={onClose} />)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledTimes(1)

    rerender(<Trap open onClose={onClose} closeOnEsc={false} />)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('alla chiusura restituisce il focus al trigger', () => {
    const { rerender } = render(
      <>
        <button type="button">apri</button>
        <Trap open={false} onClose={() => {}} />
      </>,
    )
    const trigger = screen.getByRole('button', { name: 'apri' })
    trigger.focus()

    rerender(
      <>
        <button type="button">apri</button>
        <Trap open onClose={() => {}} />
      </>,
    )
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'primo' }))

    rerender(
      <>
        <button type="button">apri</button>
        <Trap open={false} onClose={() => {}} />
      </>,
    )
    expect(document.activeElement).toBe(trigger)
  })

  it('con dialog annidati solo il livello in cima gestisce Esc', () => {
    const firstClose = vi.fn()
    const secondClose = vi.fn()
    const { rerender } = render(
      <>
        <Trap open onClose={firstClose} />
        <Trap open onClose={secondClose} />
      </>,
    )

    fireEvent.keyDown(document, { key: 'Escape' })
    expect(secondClose).toHaveBeenCalledTimes(1)
    expect(firstClose).not.toHaveBeenCalled()

    rerender(
      <>
        <Trap open onClose={firstClose} />
        <Trap open={false} onClose={secondClose} />
      </>,
    )
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(firstClose).toHaveBeenCalledTimes(1)
  })
})
