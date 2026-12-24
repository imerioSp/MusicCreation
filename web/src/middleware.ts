import { NextRequest, NextResponse } from 'next/server'

export function middleware(req: NextRequest) {
  const { pathname } = req.nextUrl
  const isProtectedPage =
    !pathname.startsWith('/login') &&
    !pathname.startsWith('/api/gui/auth') &&
    !pathname.startsWith('/_next') &&
    !pathname.startsWith('/favicon') &&
    pathname !== '/robots.txt'
  if (!isProtectedPage) return NextResponse.next()

  const cookie = req.cookies.get('mc_gui_session')?.value
  if (!cookie) {
    if (pathname.startsWith('/api/gui/')) {
      return NextResponse.json({ ok: false, error: 'unauthorized' }, { status: 401 })
    }
    const url = req.nextUrl.clone()
    url.pathname = '/login'
    return NextResponse.redirect(url)
  }

  if (pathname.startsWith('/api/gui/') && ['POST', 'PUT', 'PATCH', 'DELETE'].includes(req.method)) {
    const host = req.headers.get('host')
    const sourceHeader = req.headers.get('origin') || req.headers.get('referer')
    if (!host || !sourceHeader) {
      return NextResponse.json({ ok: false, error: 'csrf' }, { status: 403 })
    }
    try {
      const parsed = new URL(sourceHeader)
      if (parsed.host !== host) {
        return NextResponse.json({ ok: false, error: 'csrf' }, { status: 403 })
      }
    } catch {
      return NextResponse.json({ ok: false, error: 'csrf' }, { status: 403 })
    }
  }
  return NextResponse.next()
}

export const config = { matcher: ['/((?!_next/static|_next/image|favicon.ico).*)'] }
