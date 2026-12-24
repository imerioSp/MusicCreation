import { describe, expect, it } from 'vitest'
import { NextRequest } from 'next/server'
import { middleware } from '@/middleware'

const COOKIE = 'mc_gui_session'

function req(path: string, init: { method?: string; cookie?: string; origin?: string; host?: string } = {}) {
  const headers: Record<string, string> = {}
  if (init.cookie) headers.cookie = `${COOKIE}=${init.cookie}`
  if (init.origin) headers.origin = init.origin
  if (init.host) headers.host = init.host
  return new NextRequest(`http://localhost:3000${path}`, { method: init.method || 'GET', headers })
}

function passed(res: Response) {
  return res.headers.get('x-middleware-next') === '1'
}

describe('middleware auth/session gate', () => {
  it('leaves the login page public', () => {
    const res = middleware(req('/login'))
    expect(passed(res)).toBe(true)
  })

  it('redirects unauthenticated pages to login', () => {
    const res = middleware(req('/dashboard'))
    expect(res.status).toBe(307)
    expect(res.headers.get('location')).toContain('/login')
  })

  it('returns 401 JSON for unauthenticated GUI APIs', () => {
    const res = middleware(req('/api/gui/releases'))
    expect(res.status).toBe(401)
  })

  it('lets an authenticated GET through', () => {
    const res = middleware(req('/api/gui/releases', { cookie: 'token' }))
    expect(passed(res)).toBe(true)
  })

  it('blocks a mutating request without origin/referer (CSRF)', () => {
    const res = middleware(req('/api/gui/music/generate', { method: 'POST', cookie: 'token', host: 'localhost:3000' }))
    expect(res.status).toBe(403)
  })

  it('blocks a mutating request from another origin (CSRF)', () => {
    const res = middleware(
      req('/api/gui/music/generate', { method: 'POST', cookie: 'token', host: 'localhost:3000', origin: 'https://evil.example' }),
    )
    expect(res.status).toBe(403)
  })

  it('allows a mutating request from the same origin', () => {
    const res = middleware(
      req('/api/gui/music/generate', { method: 'POST', cookie: 'token', host: 'localhost:3000', origin: 'http://localhost:3000' }),
    )
    expect(passed(res)).toBe(true)
  })
})
