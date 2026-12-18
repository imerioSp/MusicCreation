// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook } from '@testing-library/react'
import { AUTO_REFRESH_MS, useAutoRefresh } from '@/lib/use-auto-refresh'

/** Cambia la visibilità della scheda come farebbe il browser. */
function setVisibility(state: 'visible' | 'hidden') {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state })
  document.dispatchEvent(new Event('visibilitychange'))
}

describe('useAutoRefresh', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    setVisibility('visible')
  })
  afterEach(() => vi.useRealTimers())

  it('non chiama nulla senza elementi in corso', () => {
    const onRefresh = vi.fn()
    renderHook(() => useAutoRefresh({ enabled: false, onRefresh }))
    act(() => vi.advanceTimersByTime(AUTO_REFRESH_MS * 3))
    expect(onRefresh).not.toHaveBeenCalled()
  })

  it('aggiorna ogni 15 secondi quando c’è un elemento in corso', () => {
    const onRefresh = vi.fn()
    renderHook(() => useAutoRefresh({ enabled: true, onRefresh }))
    act(() => vi.advanceTimersByTime(AUTO_REFRESH_MS - 1))
    expect(onRefresh).not.toHaveBeenCalled()
    act(() => vi.advanceTimersByTime(1))
    expect(onRefresh).toHaveBeenCalledTimes(1)
    act(() => vi.advanceTimersByTime(AUTO_REFRESH_MS))
    expect(onRefresh).toHaveBeenCalledTimes(2)
  })

  it('si ferma con la scheda nascosta e riparte al ritorno, con un aggiornamento subito', () => {
    const onRefresh = vi.fn()
    renderHook(() => useAutoRefresh({ enabled: true, onRefresh }))
    act(() => setVisibility('hidden'))
    act(() => vi.advanceTimersByTime(AUTO_REFRESH_MS * 3))
    expect(onRefresh).not.toHaveBeenCalled()
    act(() => setVisibility('visible'))
    expect(onRefresh).toHaveBeenCalledTimes(1)
    act(() => vi.advanceTimersByTime(AUTO_REFRESH_MS))
    expect(onRefresh).toHaveBeenCalledTimes(2)
  })

  it('non avvia il timer se la scheda è già nascosta', () => {
    setVisibility('hidden')
    const onRefresh = vi.fn()
    renderHook(() => useAutoRefresh({ enabled: true, onRefresh }))
    act(() => vi.advanceTimersByTime(AUTO_REFRESH_MS * 2))
    expect(onRefresh).not.toHaveBeenCalled()
  })

  it('il refresh manuale funziona anche senza auto-refresh', () => {
    const onRefresh = vi.fn()
    const { result } = renderHook(() => useAutoRefresh({ enabled: false, onRefresh }))
    act(() => result.current.refreshNow())
    expect(onRefresh).toHaveBeenCalledTimes(1)
  })

  it('smette di aggiornare allo smontaggio', () => {
    const onRefresh = vi.fn()
    const { unmount } = renderHook(() => useAutoRefresh({ enabled: true, onRefresh }))
    unmount()
    act(() => vi.advanceTimersByTime(AUTO_REFRESH_MS * 2))
    expect(onRefresh).not.toHaveBeenCalled()
  })
})
