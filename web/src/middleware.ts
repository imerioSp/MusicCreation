import { NextRequest, NextResponse } from 'next/server'

export function middleware(req: NextRequest) {
  const { pathname } = req.nextUrl
  const isProtectedPage = !pathname.startsWith('/login') && !pathname.startsWith('/api/gui/auth') && !pathname.startsWith('/_next') && !pathname.startsWith('/favicon')
  if (!isProtectedPage) return NextResponse.next()
  const cookie = req.cookies.get('mc_gui_session')?.value
  if (!cookie) {
    if (pathname.startsWith('/api/gui/')) return NextResponse.json({ ok: false, error: 'unauthorized' }, { status: 401 })
    const url = req.nextUrl.clone(); url.pathname = '/login'; return NextResponse.redirect(url)
  }
  if (pathname.startsWith('/api/gui/') && ['POST','PUT','PATCH','DELETE'].includes(req.method)) {
    const origin = req.headers.get('origin')
    const host = req.headers.get('host')
    if (origin && host) {
      try { const o = new URL(origin); if (o.host !== host) return NextResponse.json({ ok: false, error: 'csrf' }, { status: 403 }) }
      catch { return NextResponse.json({ ok: false, error: 'csrf' }, { status: 403 }) }
    }
  }
  return NextResponse.next()
}

export const config = { matcher: ['/((?!_next/static|_next/image|favicon.ico).*)'] }
