import { beforeEach, describe, expect, it, vi } from 'vitest'
import { NextRequest } from 'next/server'

vi.mock('@/lib/auth', () => ({
  requireAdmin: vi.fn(),
  audit: vi.fn(),
  getSession: vi.fn(),
  destroySession: vi.fn(),
}))
vi.mock('@/lib/internal-api', () => ({ internalGet: vi.fn(), internalPost: vi.fn() }))

import { audit, destroySession, getSession, requireAdmin } from '@/lib/auth'
import { internalGet, internalPost } from '@/lib/internal-api'
import { POST as logout } from '@/app/api/gui/auth/logout/route'
import { GET as me } from '@/app/api/gui/auth/me/route'
import { GET as subscriptions } from '@/app/api/gui/costs/subscriptions/route'
import { POST as subscriptionStatus } from '@/app/api/gui/costs/subscriptions/[id]/status/route'
import { GET as costsSummary } from '@/app/api/gui/costs/summary/route'
import { GET as curators } from '@/app/api/gui/curators/route'
import { GET as dashboard } from '@/app/api/gui/dashboard/route'
import { GET as jobs } from '@/app/api/gui/jobs/route'
import { POST as mailAction } from '@/app/api/gui/mail/[kind]/[id]/[action]/route'
import { GET as mailPending } from '@/app/api/gui/mail/pending/route'
import { POST as musicIdeaAction } from '@/app/api/gui/music/ideas/[id]/[action]/route'
import { POST as musicTranslate } from '@/app/api/gui/music/translate/route'
import { GET as releases } from '@/app/api/gui/releases/route'
import { GET as releasesCatalog } from '@/app/api/gui/releases/catalog/route'
import { GET as securityStatus } from '@/app/api/gui/security/webhook/route'
import { POST as refreshLink } from '@/app/api/gui/tokens/refresh-link/route'
import { GET as tokensStatus } from '@/app/api/gui/tokens/status/route'
import { POST as youtubeAuditRun } from '@/app/api/gui/youtube/audit/run/route'

const requireAdminMock = vi.mocked(requireAdmin)
const auditMock = vi.mocked(audit)
const getSessionMock = vi.mocked(getSession)
const destroySessionMock = vi.mocked(destroySession)
const internalGetMock = vi.mocked(internalGet)
const internalPostMock = vi.mocked(internalPost)

const USER_ID = 'user-123456'
const session = { userId: USER_ID, user: { role: 'ADMIN' } } as never

const params = <T extends Record<string, string>>(value: T) => ({ params: Promise.resolve(value) })
const postReq = (path: string, body?: unknown) =>
  new NextRequest(`http://localhost:3000${path}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
const rawPostReq = (path: string, raw: string) =>
  new NextRequest(`http://localhost:3000${path}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: raw,
  })

beforeEach(() => {
  vi.clearAllMocks()
  requireAdminMock.mockResolvedValue(session)
  getSessionMock.mockResolvedValue(session)
  internalGetMock.mockResolvedValue({ ok: true, data: { items: [] } })
  internalPostMock.mockResolvedValue({ ok: true, data: { done: true } })
})

describe('bridge routes: autenticazione obbligatoria', () => {
  const protectedRoutes: Array<[string, () => Promise<Response>]> = [
    ['auth/me', () => me()],
    ['costs/subscriptions', () => subscriptions()],
    ['costs/subscriptions/[id]/status', () => subscriptionStatus(postReq('/api/gui/costs/subscriptions/s1/status', { status: 'active' }), params({ id: 's1' }))],
    ['costs/summary', () => costsSummary()],
    ['curators', () => curators()],
    ['dashboard', () => dashboard()],
    ['jobs', () => jobs()],
    ['mail/pending', () => mailPending()],
    ['mail/[kind]/[id]/[action]', () => mailAction(postReq('/api/gui/mail/mail/m1/approve'), params({ kind: 'mail', id: 'm1', action: 'approve' }))],
    ['music/ideas/[id]/[action]', () => musicIdeaAction(postReq('/api/gui/music/ideas/i1/approve'), params({ id: 'i1', action: 'approve' }))],
    ['music/translate', () => musicTranslate(postReq('/api/gui/music/translate', {}))],
    ['releases', () => releases()],
    ['releases/catalog', () => releasesCatalog()],
    ['security/webhook', () => securityStatus()],
    ['tokens/refresh-link', () => refreshLink(postReq('/api/gui/tokens/refresh-link', { channel: 'channel_b' }))],
    ['tokens/status', () => tokensStatus()],
    ['youtube/audit/run', () => youtubeAuditRun()],
  ]

  it.each(protectedRoutes)('%s risponde 401 senza admin e non chiama il bot', async (_name, call) => {
    requireAdminMock.mockResolvedValue(null)
    const res = await call()
    expect(res.status).toBe(401)
    expect((await res.json()).error).toBe('unauthorized')
    expect(internalGetMock).not.toHaveBeenCalled()
    expect(internalPostMock).not.toHaveBeenCalled()
  })
})

describe('bridge routes: inoltro e dati', () => {
  const readonlyRoutes: Array<[string, () => Promise<Response>, string]> = [
    ['costs/subscriptions', () => subscriptions(), '/api/internal/costs/subscriptions'],
    ['curators', () => curators(), '/api/internal/curators'],
    ['dashboard', () => dashboard(), '/api/internal/dashboard'],
    ['jobs', () => jobs(), '/api/internal/jobs'],
    ['mail/pending', () => mailPending(), '/api/internal/mail/pending'],
    ['releases', () => releases(), '/api/internal/releases'],
    ['releases/catalog', () => releasesCatalog(), '/api/internal/releases/catalog'],
    ['security/webhook', () => securityStatus(), '/api/internal/security/status'],
    ['tokens/status', () => tokensStatus(), '/api/internal/tokens/status'],
  ]

  it.each(readonlyRoutes)('%s inoltra al percorso interno e restituisce i dati', async (_name, call, path) => {
    internalGetMock.mockResolvedValue({ ok: true, data: { items: [{ id: 1 }] } })
    const res = await call()
    expect(res.status).toBe(200)
    expect(internalGetMock).toHaveBeenCalledWith(path)
    expect(await res.json()).toEqual({ ok: true, data: { items: [{ id: 1 }] } })
  })

  it.each(readonlyRoutes)('%s mappa un errore upstream su 502 con il codice', async (_name, call) => {
    internalGetMock.mockResolvedValue({ ok: false, error: 'upstream_timeout' })
    const res = await call()
    expect(res.status).toBe(502)
    expect((await res.json()).error).toBe('upstream_timeout')
  })

  it('auth/me non chiama il bot e maschera l’id utente', async () => {
    const res = await me()
    expect(internalGetMock).not.toHaveBeenCalled()
    expect(await res.json()).toEqual({ ok: true, data: { role: 'ADMIN', userIdMasked: 'user-1…' } })
  })

  it('costs/summary estrae summary quando presente e altrimenti passa il dato intero', async () => {
    internalGetMock.mockResolvedValueOnce({ ok: true, data: { summary: { total: 5 }, detail: 'x' } })
    expect(await (await costsSummary()).json()).toEqual({ ok: true, data: { total: 5 } })

    internalGetMock.mockResolvedValueOnce({ ok: true, data: { total: 7 } })
    expect(await (await costsSummary()).json()).toEqual({ ok: true, data: { total: 7 } })
  })

  it('costs/summary usa upstream_error quando il bot non dà un codice', async () => {
    internalGetMock.mockResolvedValue({ ok: false })
    const res = await costsSummary()
    expect(res.status).toBe(502)
    expect((await res.json()).error).toBe('upstream_error')
  })

  it('logout distrugge la sessione, registra l’audit e non chiama il bot', async () => {
    const res = await logout()
    expect(destroySessionMock).toHaveBeenCalledTimes(1)
    expect(auditMock).toHaveBeenCalledWith('logout', 'auth', USER_ID, undefined, USER_ID)
    expect(internalGetMock).not.toHaveBeenCalled()
    expect(await res.json()).toEqual({ ok: true, data: { authenticated: false } })
  })

  it('logout senza sessione non scrive audit ma chiude comunque il cookie', async () => {
    getSessionMock.mockResolvedValue(null)
    const res = await logout()
    expect(destroySessionMock).toHaveBeenCalledTimes(1)
    expect(auditMock).not.toHaveBeenCalled()
    expect(res.status).toBe(200)
  })
})

describe('bridge routes: azioni POST', () => {
  it('cambia stato abbonamento: id codificato, body validato e audit', async () => {
    const res = await subscriptionStatus(postReq('/api/gui/costs/subscriptions/sub%2F1/status', { status: 'paused' }), params({ id: 'sub/1' }))
    expect(res.status).toBe(200)
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/costs/subscriptions/sub%2F1/status', { status: 'paused' })
    expect(auditMock).toHaveBeenCalledWith('subscription_status', 'subscription', 'sub/1', { status: 'paused' }, USER_ID)
  })

  it('rifiuta uno stato abbonamento non valido prima di chiamare il bot', async () => {
    const res = await subscriptionStatus(postReq('/api/gui/costs/subscriptions/s1/status', { status: 'boh' }), params({ id: 's1' }))
    expect(res.status).toBe(400)
    expect((await res.json()).error).toBe('invalid_body')
    expect(internalPostMock).not.toHaveBeenCalled()
  })

  it('azione mail valida: inoltra e registra audit', async () => {
    const res = await mailAction(postReq('/api/gui/mail/unsub/u1/discard'), params({ kind: 'unsub', id: 'u1', action: 'discard' }))
    expect(res.status).toBe(200)
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/mail/unsub/u1/discard', {})
    expect(auditMock).toHaveBeenCalledWith('mail_unsub_discard', 'unsub', 'u1', undefined, USER_ID)
  })

  it.each([
    ['kind sconosciuto', { kind: 'spam', id: 'm1', action: 'approve' }],
    ['azione sconosciuta', { kind: 'mail', id: 'm1', action: 'delete' }],
  ])('azione mail: %s → 400 invalid_params', async (_name, routeParams) => {
    const res = await mailAction(postReq('/api/gui/mail/x'), params(routeParams))
    expect(res.status).toBe(400)
    expect((await res.json()).error).toBe('invalid_params')
    expect(internalPostMock).not.toHaveBeenCalled()
  })

  it('idea musicale approvata: inoltra senza body e registra audit', async () => {
    const res = await musicIdeaAction(postReq('/api/gui/music/ideas/i1/approve'), params({ id: 'i1', action: 'approve' }))
    expect(res.status).toBe(200)
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/music/ideas/i1/approve', {})
    expect(auditMock).toHaveBeenCalledWith('music_approve', 'idea', 'i1', undefined, USER_ID)
  })

  it('valutazione idea: valida il voto e lo inoltra', async () => {
    await musicIdeaAction(postReq('/api/gui/music/ideas/i1/rate', { rating: '5' }), params({ id: 'i1', action: 'rate' }))
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/music/ideas/i1/rate', { rating: '5' })
    expect(auditMock).toHaveBeenCalledWith('music_rate', 'idea', 'i1', { rating: '5' }, USER_ID)

    const bad = await musicIdeaAction(postReq('/api/gui/music/ideas/i1/rate', {}), params({ id: 'i1', action: 'rate' }))
    expect(bad.status).toBe(400)
    expect((await bad.json()).error).toBe('invalid_body')
  })

  it('idea musicale: azione sconosciuta → 400', async () => {
    const res = await musicIdeaAction(postReq('/api/gui/music/ideas/i1/delete'), params({ id: 'i1', action: 'delete' }))
    expect(res.status).toBe(400)
    expect((await res.json()).error).toBe('invalid_action')
  })

  it('traduzione: body valido inoltrato e audit sul workflow', async () => {
    await musicTranslate(postReq('/api/gui/music/translate', { idea_id: 'i1', title: 'Ciao' }))
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/music/translate', { idea_id: 'i1', title: 'Ciao' })
    expect(auditMock).toHaveBeenCalledWith('music_translate', 'workflow', 'i1', { title: 'Ciao' }, USER_ID)
  })

  it('traduzione: titolo troppo lungo → 400', async () => {
    const res = await musicTranslate(postReq('/api/gui/music/translate', { title: 'x'.repeat(201) }))
    expect(res.status).toBe(400)
    expect(internalPostMock).not.toHaveBeenCalled()
  })

  it('refresh link: canale ammesso e audit', async () => {
    await refreshLink(postReq('/api/gui/tokens/refresh-link', { channel: 'channel_a' }))
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/tokens/refresh-link', { channel: 'channel_a' })
    expect(auditMock).toHaveBeenCalledWith('token_refresh_link', 'oauth', 'channel_a', { channel: 'channel_a' }, USER_ID)
  })

  it('refresh link: canale non ammesso → 400', async () => {
    const res = await refreshLink(postReq('/api/gui/tokens/refresh-link', { channel: 'altro' }))
    expect(res.status).toBe(400)
    expect(internalPostMock).not.toHaveBeenCalled()
  })

  it('avvio audit YouTube: inoltra e registra audit senza id', async () => {
    await youtubeAuditRun()
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/youtube/audit/run', {})
    expect(auditMock).toHaveBeenCalledWith('youtube_audit_run', 'workflow', undefined, undefined, USER_ID)
  })

  it.each([
    ['stato abbonamento', () => subscriptionStatus(postReq('/x', { status: 'active' }), params({ id: 's1' }))],
    ['azione mail', () => mailAction(postReq('/x'), params({ kind: 'mail', id: 'm1', action: 'approve' }))],
    ['idea musicale', () => musicIdeaAction(postReq('/x'), params({ id: 'i1', action: 'approve' }))],
    ['traduzione', () => musicTranslate(postReq('/x', {}))],
    ['refresh link', () => refreshLink(postReq('/x', { channel: 'channel_b' }))],
    ['audit YouTube', () => youtubeAuditRun()],
  ])('%s: errore upstream → 502', async (_name, call) => {
    internalPostMock.mockResolvedValue({ ok: false, error: 'upstream_unreachable' })
    const res = await call()
    expect(res.status).toBe(502)
    expect((await res.json()).error).toBe('upstream_unreachable')
    expect(auditMock).not.toHaveBeenCalled()
  })
})

describe('bridge routes: contratti negativi', () => {
  it.each([
    ['stato abbonamento', () => subscriptionStatus(rawPostReq('/x', '{non-json'), params({ id: 's1' }))],
    ['idea musicale (rate)', () => musicIdeaAction(rawPostReq('/x', '{non-json'), params({ id: 'i1', action: 'rate' }))],
    ['traduzione', () => musicTranslate(rawPostReq('/x', '{non-json'))],
    ['refresh link', () => refreshLink(rawPostReq('/x', '{non-json'))],
  ])('%s: JSON invalido → 400 invalid_body senza chiamare il bot', async (_name, call) => {
    const res = await call()
    expect(res.status).toBe(400)
    expect((await res.json()).error).toBe('invalid_body')
    expect(internalPostMock).not.toHaveBeenCalled()
  })

  it('azione mail: JSON invalido non manda in crash (body ignorato)', async () => {
    const res = await mailAction(rawPostReq('/x', '{non-json'), params({ kind: 'mail', id: 'm1', action: 'approve' }))
    expect(res.status).toBe(200)
    expect(internalPostMock).toHaveBeenCalledWith('/api/internal/mail/mail/m1/approve', {})
  })

  const routeModules: Array<[string, () => Promise<Record<string, unknown>>, string[]]> = [
    ['auth/logout', () => import('@/app/api/gui/auth/logout/route'), ['POST']],
    ['auth/me', () => import('@/app/api/gui/auth/me/route'), ['GET']],
    ['dashboard', () => import('@/app/api/gui/dashboard/route'), ['GET']],
    ['jobs', () => import('@/app/api/gui/jobs/route'), ['GET']],
    ['costs/subscriptions/[id]/status', () => import('@/app/api/gui/costs/subscriptions/[id]/status/route'), ['POST']],
    ['mail/[kind]/[id]/[action]', () => import('@/app/api/gui/mail/[kind]/[id]/[action]/route'), ['POST']],
    ['music/translate', () => import('@/app/api/gui/music/translate/route'), ['POST']],
    ['tokens/status', () => import('@/app/api/gui/tokens/status/route'), ['GET']],
    ['youtube/audit/run', () => import('@/app/api/gui/youtube/audit/run/route'), ['POST']],
  ]

  it.each(routeModules)('%s espone solo i metodi HTTP previsti', async (_name, load, methods) => {
    const mod = await load()
    for (const verb of ['GET', 'POST', 'PUT', 'PATCH', 'DELETE']) {
      if (methods.includes(verb)) expect(typeof mod[verb]).toBe('function')
      else expect(mod[verb]).toBeUndefined()
    }
  })

  it.each(readonlyRouteCalls())('%s: upstream con shape inattesa non manda in crash', async (_name, call) => {
    internalGetMock.mockResolvedValue({ ok: true })
    const res = await call()
    expect(res.status).toBe(200)
    expect(await res.json()).toEqual({ ok: true })
  })

  it.each([
    ['stato abbonamento', () => subscriptionStatus(postReq('/x', { status: 'active' }), params({ id: 's1' }))],
    ['traduzione', () => musicTranslate(postReq('/x', { title: 'Ciao' }))],
  ])('%s: errore upstream senza codice → 502 upstream_error', async (_name, call) => {
    internalPostMock.mockResolvedValue({ ok: false, error: '' })
    const res = await call()
    expect(res.status).toBe(502)
    expect((await res.json()).error).toBe('upstream_error')
  })
})

function readonlyRouteCalls(): Array<[string, () => Promise<Response>]> {
  return [
    ['costs/subscriptions', () => subscriptions()],
    ['curators', () => curators()],
    ['dashboard', () => dashboard()],
    ['jobs', () => jobs()],
    ['mail/pending', () => mailPending()],
    ['releases', () => releases()],
    ['releases/catalog', () => releasesCatalog()],
    ['security/webhook', () => securityStatus()],
    ['tokens/status', () => tokensStatus()],
  ]
}
