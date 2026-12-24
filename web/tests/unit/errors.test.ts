import { describe, expect, it } from 'vitest'
import { humanError } from '@/lib/errors'

describe('humanError', () => {
  it('spiega un tono non valido e conserva il codice in dettaglio', () => {
    const { message, detail } = humanError('invalid_tone:sarcastico')
    expect(message).toContain('Tono non valido')
    expect(detail).toBe('invalid_tone:sarcastico')
  })

  it('distingue un errore di configurazione da una sessione scaduta', () => {
    const { message } = humanError('config_error:INTERNAL_API_SECRET')
    expect(message).toContain('Configurazione mancante')
    expect(message).not.toContain('Sessione scaduta')
  })

  it('traduce gli errori noti e lascia un messaggio generico per gli altri', () => {
    expect(humanError('upstream_timeout').message).toContain('troppo tempo')
    expect(humanError('qualcosa_di_nuovo').message).toBe('Azione non riuscita. Riprova.')
    expect(humanError().message).toBe('Azione non riuscita. Riprova.')
  })
})
