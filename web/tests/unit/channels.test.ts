import { describe, expect, it } from 'vitest'
import { channelLabel, channelSlug, parseChannels } from '@/lib/channels'
import { frequencyLabel } from '@/lib/format'
import { loginErrorMessage } from '@/lib/login-errors'
import { statusInfo } from '@/lib/status'

describe('canali configurabili', () => {
  it('usa nomi neutri senza configurazione', () => {
    expect(parseChannels('').map((c) => [c.slug, c.label])).toEqual([
      ['channel_a', 'Channel A'],
      ['channel_b', 'Channel B'],
    ])
    expect(channelSlug('Channel B')).toBe('channel_b')
    expect(channelLabel('channel_a')).toBe('Channel A')
    expect(channelLabel('altro')).toBe('altro')
  })
  it('legge nomi e alias dallo stesso JSON del bot', () => {
    const [a] = parseChannels('{"channel_a":{"name":"Studio","aliases":["vecchio nome"]}}')
    expect(a).toEqual({ slug: 'channel_a', label: 'Studio', aliases: ['vecchio nome'] })
  })
  it('rifiuta una configurazione non valida', () => {
    expect(() => parseChannels('[1]')).toThrow(/CHANNELS_CONFIG/)
    expect(() => parseChannels('{')).toThrow(/CHANNELS_CONFIG/)
  })
})

describe('testi leggibili', () => {
  it('non mostra codici tecnici', () => {
    expect(loginErrorMessage('invalid_credentials')).toMatch(/Password non corretta/)
    expect(loginErrorMessage('boh')).not.toContain('boh')
    expect(frequencyLabel('monthly')).toBe('mensile')
    expect(statusInfo('proposed').label).toBe('Proposta')
  })
})
