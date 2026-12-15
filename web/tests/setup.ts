import { afterEach } from 'vitest'
import { cleanup } from '@testing-library/react'

// I test di interazione girano in jsdom (docblock `@vitest-environment jsdom`):
// qui si smonta il DOM tra un test e l'altro, così non restano listener o focus
// aperti che farebbero fallire il test successivo.
afterEach(() => {
  cleanup()
})
