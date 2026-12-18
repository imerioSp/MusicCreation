'use client'

import { useCallback, useEffect, useRef } from 'react'

/** Intervallo dell'auto-refresh degli stati «In corso» (D-08). */
export const AUTO_REFRESH_MS = 15_000

type AutoRefreshOptions = {
  /** Aggiorna solo se nella vista c'è almeno un elemento in corso. */
  enabled: boolean
  /** Ricarica silenziosa: non deve svuotare la vista né mostrare lo skeleton. */
  onRefresh: () => void | Promise<void>
  intervalMs?: number
}

/**
 * Auto-refresh degli stati «In corso» (D-08): nessun timer quando non ci sono
 * elementi in corso o la scheda è nascosta. Al ritorno visibile aggiorna subito
 * una volta e riprende il timer. Il callback vive in un ref, così un cambio di
 * filtri non riavvia il conteggio.
 */
export function useAutoRefresh({ enabled, onRefresh, intervalMs = AUTO_REFRESH_MS }: AutoRefreshOptions) {
  const callback = useRef(onRefresh)
  useEffect(() => {
    callback.current = onRefresh
  }, [onRefresh])

  /** Aggiornamento manuale: sempre disponibile, anche senza auto-refresh. */
  const refreshNow = useCallback(() => {
    void callback.current()
  }, [])

  useEffect(() => {
    if (!enabled || typeof document === 'undefined') return
    let timer: ReturnType<typeof setInterval> | null = null
    const isVisible = () => document.visibilityState === 'visible'
    const stop = () => {
      if (timer !== null) {
        clearInterval(timer)
        timer = null
      }
    }
    const start = () => {
      if (timer !== null || !isVisible()) return
      timer = setInterval(() => {
        if (isVisible()) void callback.current()
      }, intervalMs)
    }
    const onVisibilityChange = () => {
      if (!isVisible()) {
        stop()
        return
      }
      // Tornando sulla scheda i dati possono essere vecchi: una ricarica subito.
      void callback.current()
      start()
    }
    start()
    document.addEventListener('visibilitychange', onVisibilityChange)
    return () => {
      stop()
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
  }, [enabled, intervalMs])

  return { refreshNow }
}
