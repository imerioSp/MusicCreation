import { ok } from '@/lib/api-response'
import { audit, destroySession, getSession } from '@/lib/auth'
export async function POST() { const s = await getSession(); await destroySession(); if (s) await audit('logout', 'auth', s.userId, undefined, s.userId); return ok({ authenticated: false }) }
