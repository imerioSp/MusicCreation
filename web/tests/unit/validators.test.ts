import { describe, expect, it } from 'vitest'
import { generateSchema, loginSchema, refreshLinkSchema, subStatusSchema } from '@/lib/validators'
describe('validators', () => {
  it('login schema requires password', () => { expect(loginSchema.safeParse({ password: 'x' }).success).toBe(true); expect(loginSchema.safeParse({}).success).toBe(false) })
  it('generate schema requires prompt', () => { expect(generateSchema.safeParse({ prompt: 'ciao' }).success).toBe(true); expect(generateSchema.safeParse({ prompt: '' }).success).toBe(false) })
  it('refresh link allows only known channels', () => { expect(refreshLinkSchema.safeParse({ channel: 'itphonk' }).success).toBe(true); expect(refreshLinkSchema.safeParse({ channel: 'bad' }).success).toBe(false) })
  it('subscription status is limited', () => { expect(subStatusSchema.safeParse({ status: 'active' }).success).toBe(true); expect(subStatusSchema.safeParse({ status: 'nope' }).success).toBe(false) })
})
