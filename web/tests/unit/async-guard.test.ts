import { describe, expect, it } from 'vitest'
import { isCurrentToken, isSameSelection, nextToken, type RequestToken } from '@/lib/async-guard'

describe('guardie async: risposte fuori ordine', () => {
  it('applica solo la risposta della richiesta più recente', () => {
    const token: RequestToken = { current: 0 }
    const first = nextToken(token)
    const second = nextToken(token)
    expect(isCurrentToken(token, first)).toBe(false)
    expect(isCurrentToken(token, second)).toBe(true)
  })

  it('scarta una risposta se la selezione è cambiata durante l’attesa', () => {
    // Scenario della race UI: apro A, parte l'azione, poi clicco B.
    const requestedId = 'A'
    const currentId = 'B'
    expect(isSameSelection(requestedId, currentId)).toBe(false)
    expect(isSameSelection('B', currentId)).toBe(true)
  })

  it('confronta gli id anche se numerici o assenti', () => {
    expect(isSameSelection(42, '42')).toBe(true)
    expect(isSameSelection(null, '42')).toBe(false)
    expect(isSameSelection('42', null)).toBe(false)
    expect(isSameSelection(undefined, undefined)).toBe(false)
  })
})
