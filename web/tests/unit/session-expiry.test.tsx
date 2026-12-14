import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { SessionExpiredDialog } from '@/components/SessionExpiredDialog'
import { humanError } from '@/lib/errors'
import { isUnauthorized } from '@/lib/session-expiry'

describe('sessione scaduta', () => {
  it('riconosce i 401 di middleware e API', () => {
    for (const error of ['unauthorized', 'http_401', 'unauthorized:token', 'HTTP_401']) {
      expect(isUnauthorized(error)).toBe(true)
    }
    for (const error of ['upstream_error', 'invalid_credentials', 'timeout', '', null, undefined]) {
      expect(isUnauthorized(error)).toBe(false)
    }
  })

  it('il messaggio umano parla di sessione e di nuovo accesso, non di ricaricare', () => {
    const { message } = humanError('unauthorized')
    expect(message).toContain('Sessione scaduta')
    expect(message).toContain('accedi di nuovo')
    expect(message).not.toContain('ricarica')
  })

  it('il dialogo ha ruolo, messaggio, campo password e CTA Accedi, senza X di chiusura', () => {
    const markup = renderToStaticMarkup(<SessionExpiredDialog open onClose={() => {}} />)
    expect(markup).toContain('role="dialog"')
    expect(markup).toContain('aria-modal="true"')
    expect(markup).toContain('Sessione scaduta')
    expect(markup).toContain('La bozza, la selezione e gli esiti restano qui')
    expect(markup).toContain('type="password"')
    expect(markup).toContain('autoComplete="current-password"')
    expect(markup).toContain('Accedi')
    expect(markup).not.toContain('aria-label="Chiudi"')
  })

  it('chiuso non renderizza nulla', () => {
    expect(renderToStaticMarkup(<SessionExpiredDialog open={false} onClose={() => {}} />)).toBe('')
  })
})
