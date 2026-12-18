import { describe, expect, it } from 'vitest'
import { hasInProgressPlatform } from '@/lib/platforms'
import { isInProgressStatus } from '@/lib/status'

describe('stati in corso (D-08)', () => {
  it('riconosce gli stati di lavoro in corso', () => {
    expect(isInProgressStatus('in_progress')).toBe(true)
    expect(isInProgressStatus('QUEUED')).toBe(true)
    expect(isInProgressStatus('dispatching')).toBe(true)
    expect(isInProgressStatus('pending')).toBe(false)
    expect(isInProgressStatus('applied')).toBe(false)
    expect(isInProgressStatus(undefined)).toBe(false)
  })

  it('riconosce una piattaforma in invio da platform_attempts e last_outcomes', () => {
    expect(hasInProgressPlatform({ platform_attempts: { tiktok: { state: 'dispatching' } } })).toBe(true)
    expect(hasInProgressPlatform({ last_outcomes: { tiktok: 'in corso: nuovo tentativo' } })).toBe(true)
    expect(hasInProgressPlatform({ last_outcomes: { tiktok: 'OK pubblicato' } })).toBe(false)
    expect(hasInProgressPlatform({ platform_attempts: { tiktok: { state: 'error' } } })).toBe(false)
    expect(hasInProgressPlatform({})).toBe(false)
    expect(hasInProgressPlatform(null)).toBe(false)
  })
})
