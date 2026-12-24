'use client'

import { useEffect, useRef } from 'react'

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

/**
 * Pila dei trap aperti: con dialog annidati (es. conferma dentro un Drawer)
 * solo il livello in cima gestisce Esc e Tab, così la chiusura non si propaga
 * al contenitore sottostante.
 */
const trapStack: number[] = []
let trapSequence = 0

function isTopTrap(id: number): boolean {
  return trapStack[trapStack.length - 1] === id
}

type FocusTrapOptions = {
  initialFocusRef?: React.RefObject<HTMLElement | null>
  closeOnEsc?: boolean
}

/**
 * Focus trap condiviso per dialog, drawer e sheet:
 * salva il trigger, porta il focus dentro, cicla con Tab, chiude con Esc,
 * blocca lo scroll e restituisce il focus alla chiusura.
 */
export function useFocusTrap(
  open: boolean,
  rootRef: React.RefObject<HTMLElement | null>,
  onClose?: () => void,
  options: FocusTrapOptions = {},
) {
  const onCloseRef = useRef(onClose)
  const initialFocusRef = useRef(options.initialFocusRef)
  const closeOnEsc = options.closeOnEsc ?? true
  onCloseRef.current = onClose
  initialFocusRef.current = options.initialFocusRef

  useEffect(() => {
    if (!open) return
    const root = rootRef.current
    if (!root) return
    const rootEl = root
    const trapId = ++trapSequence
    trapStack.push(trapId)

    const trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'

    const focusables = () =>
      Array.from(rootEl.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
        (el) => !el.hasAttribute('disabled') && el.getAttribute('aria-hidden') !== 'true',
      )

    const first = initialFocusRef.current?.current ?? focusables()[0] ?? rootEl
    first.focus()

    function onKeyDown(event: KeyboardEvent) {
      // Solo il dialog in cima alla pila reagisce: niente doppia chiusura.
      if (!isTopTrap(trapId)) return
      if (event.key === 'Escape' && closeOnEsc && onCloseRef.current) {
        event.preventDefault()
        onCloseRef.current()
        return
      }
      if (event.key !== 'Tab') return
      const list = focusables()
      if (list.length === 0) {
        event.preventDefault()
        rootEl.focus()
        return
      }
      const firstEl = list[0]
      const lastEl = list[list.length - 1]
      if (event.shiftKey && document.activeElement === firstEl) {
        event.preventDefault()
        lastEl.focus()
      } else if (!event.shiftKey && document.activeElement === lastEl) {
        event.preventDefault()
        firstEl.focus()
      } else if (!rootEl.contains(document.activeElement)) {
        event.preventDefault()
        firstEl.focus()
      }
    }

    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
      const index = trapStack.indexOf(trapId)
      if (index >= 0) trapStack.splice(index, 1)
      document.body.style.overflow = previousOverflow
      trigger?.focus?.()
    }
  }, [open, rootRef, closeOnEsc])
}
