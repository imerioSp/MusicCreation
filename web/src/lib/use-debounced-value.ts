'use client'

import { useEffect, useState } from 'react'

/**
 * Ritarda l'aggiornamento di un valore: i filtri di testo libero non devono
 * lanciare una richiesta a ogni tasto. Il timer riparte a ogni modifica.
 */
export function useDebouncedValue<T>(value: T, delay = 300): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])
  return debounced
}
