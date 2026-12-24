import { describe, expect, it } from 'vitest'
import { commentDraftSchema, generateSchema, loginSchema, refreshLinkSchema, subStatusSchema } from '@/lib/validators'
import { COMMENT_TONES } from '@/lib/comments-model'
describe('validators', () => {
  it('login schema requires password', () => { expect(loginSchema.safeParse({ password: 'x' }).success).toBe(true); expect(loginSchema.safeParse({}).success).toBe(false) })
  it('generate schema requires prompt', () => { expect(generateSchema.safeParse({ prompt: 'ciao' }).success).toBe(true); expect(generateSchema.safeParse({ prompt: '' }).success).toBe(false) })
  it('refresh link allows only known channels', () => { expect(refreshLinkSchema.safeParse({ channel: 'channel_b' }).success).toBe(true); expect(refreshLinkSchema.safeParse({ channel: 'bad' }).success).toBe(false) })
  it('subscription status is limited', () => { expect(subStatusSchema.safeParse({ status: 'active' }).success).toBe(true); expect(subStatusSchema.safeParse({ status: 'nope' }).success).toBe(false) })
  it('comment draft accepts every ToneSelector tone', () => {
    for (const tone of COMMENT_TONES) expect(commentDraftSchema.safeParse({ reply_text: 'ciao', tone: tone.id }).success).toBe(true)
    expect(commentDraftSchema.safeParse({ reply_text: 'ciao', tone: 'sarcastico' }).success).toBe(false)
  })
  it('comment draft keeps tone optional and enforces the reply limits', () => {
    expect(commentDraftSchema.safeParse({ reply_text: 'ciao' }).success).toBe(true)
    expect(commentDraftSchema.safeParse({ reply_text: '' }).success).toBe(false)
    expect(commentDraftSchema.safeParse({ reply_text: 'x'.repeat(1001) }).success).toBe(false)
  })
})
