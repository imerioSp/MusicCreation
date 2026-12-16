import { afterEach } from 'vitest'

// I test di interazione girano in jsdom (docblock `@vitest-environment jsdom`):
// qui si smonta il DOM tra un test e l'altro, così non restano listener o focus
// aperti che farebbero fallire il test successivo.
// In ambiente node non c'è DOM e non serve caricare @testing-library/react:
// l'import è dinamico e avviene solo quando `document` esiste.
afterEach(async () => {
  if (typeof document === 'undefined') return
  const { cleanup } = await import('@testing-library/react')
  cleanup()
})
