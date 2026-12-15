// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const nav = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn(), pathname: '/dashboard' }))
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: nav.push, refresh: nav.refresh }),
  usePathname: () => nav.pathname,
}))
// Link reale in jsdom tenterebbe la navigazione del documento: qui resta un <a>
// che inoltra onClick, così verifichiamo il wiring senza rumore di navigazione.
vi.mock('next/link', () => ({
  default: ({ href, children, onClick, ...rest }: any) => (
    <a
      href={href}
      onClick={(event: any) => {
        event.preventDefault()
        onClick?.(event)
      }}
      {...rest}
    >
      {children}
    </a>
  ),
}))

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MobileNav } from '@/components/MobileNav'
import { Shell } from '@/components/Shell'
import { Sidebar } from '@/components/Sidebar'
import { SESSION_EXPIRED_EVENT } from '@/lib/session-expiry'

describe('Sidebar', () => {
  beforeEach(() => {
    nav.pathname = '/dashboard'
    nav.push.mockClear()
    nav.refresh.mockClear()
  })
  afterEach(() => vi.unstubAllGlobals())

  it('evidenzia la voce attiva, anche nelle sottopagine', () => {
    nav.pathname = '/comments/42'
    render(<Sidebar open={false} onClose={() => {}} />)

    expect(screen.getByRole('link', { name: /Commenti/ }).getAttribute('aria-current')).toBe('page')
    expect(screen.getByRole('link', { name: /Dashboard/ }).getAttribute('aria-current')).toBeNull()
  })

  it('il logout chiama l’API, poi porta al login e aggiorna la pagina', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true })
    vi.stubGlobal('fetch', fetchMock)
    render(<Sidebar open={false} onClose={() => {}} />)

    fireEvent.click(screen.getByRole('button', { name: 'Logout' }))

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/gui/auth/logout', { method: 'POST' }))
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith('/login'))
    expect(nav.refresh).toHaveBeenCalledTimes(1)
  })

  it('nel drawer mobile mostra le stesse voci e chiude dopo la navigazione', () => {
    const onClose = vi.fn()
    render(<Sidebar open onClose={onClose} />)

    const drawer = screen.getByRole('dialog', { name: 'Menu di navigazione' })
    fireEvent.click(within(drawer).getByRole('link', { name: /Musica/ }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})

describe('MobileNav', () => {
  beforeEach(() => {
    nav.pathname = '/videos'
  })

  it('mostra le scorciatoie, segna l’attiva e apre il menu con Altro', () => {
    const onMore = vi.fn()
    const { rerender } = render(<MobileNav onMore={onMore} menuOpen={false} />)

    expect(screen.getByRole('navigation', { name: 'Navigazione rapida' })).toBeTruthy()
    expect(screen.getByRole('link', { name: /Video/ }).getAttribute('aria-current')).toBe('page')
    const more = screen.getByRole('button', { name: /Altro/ })
    // Il menu «Altro» apre il drawer: lo stato è annunciato con haspopup/expanded.
    expect(more.getAttribute('aria-haspopup')).toBe('dialog')
    expect(more.getAttribute('aria-expanded')).toBe('false')
    // Il drawer esiste solo da aperto: aria-controls compare insieme a lui.
    expect(more.getAttribute('aria-controls')).toBeNull()
    fireEvent.click(more)
    expect(onMore).toHaveBeenCalledTimes(1)

    rerender(<MobileNav onMore={onMore} menuOpen />)
    const openMore = screen.getByRole('button', { name: /Altro/ })
    expect(openMore.getAttribute('aria-expanded')).toBe('true')
    expect(openMore.getAttribute('aria-controls')).toBe('app-sidebar')
  })
})

describe('Shell', () => {
  it('il bottone menu apre il drawer e aggiorna aria-expanded', () => {
    nav.pathname = '/dashboard'
    render(
      <Shell title="Dashboard">
        <p>Contenuto</p>
      </Shell>,
    )

    const menu = screen.getByRole('button', { name: 'Apri menu' })
    expect(menu.getAttribute('aria-expanded')).toBe('false')
    expect(document.getElementById('app-sidebar')).toBeNull()

    fireEvent.click(menu)

    expect(menu.getAttribute('aria-expanded')).toBe('true')
    expect(screen.getByRole('dialog', { name: 'Menu di navigazione' }).id).toBe('app-sidebar')
  })

  it('un 401 da qualsiasi azione apre il dialogo di riaccesso senza smontare la pagina', async () => {
    nav.pathname = '/dashboard'
    render(
      <Shell title="Dashboard">
        <p>Contenuto</p>
      </Shell>,
    )

    act(() => {
      window.dispatchEvent(new Event(SESSION_EXPIRED_EVENT))
    })

    expect(await screen.findByRole('dialog', { name: 'Sessione scaduta' })).toBeTruthy()
    expect(screen.getByText('Contenuto')).toBeTruthy()
  })
})
