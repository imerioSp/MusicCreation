// @vitest-environment jsdom
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const nav = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn(), search: '' }))
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: nav.push, replace: nav.replace, refresh: nav.refresh }),
  useSearchParams: () => new URLSearchParams(nav.search),
  usePathname: () => '/comments',
}))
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

import CommentsPage from '@/app/(dashboard)/comments/page'

type Deferred<T> = { promise: Promise<T>; resolve: (value: T) => void }
function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

const comment = (id: string, text: string, status = 'pending') => ({
  id,
  author: `Autore ${id}`,
  original_comment: text,
  status,
  platform: 'youtube',
})

/** Lascia girare promise e aggiornamenti di stato di React. */
async function flush() {
  await act(async () => {
    for (let i = 0; i < 5; i += 1) await Promise.resolve()
  })
}

describe('pagina commenti: refresh silenzioso', () => {
  let route: (url: string) => any
  let fetchMock: ReturnType<typeof vi.fn>

  beforeEach(() => {
    nav.search = ''
    route = () => ({ ok: true, data: { items: [], next_cursor: null } })
    fetchMock = vi.fn(async (input: any) => ({ json: async () => route(String(input)) }))
    vi.stubGlobal('fetch', fetchMock)
    ;(window as any).matchMedia = (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('conserva le pagine aperte con «Carica altri» e aggiorna i commenti esistenti', async () => {
    let firstPageCalls = 0
    route = (url) => {
      if (url.includes('cursor=')) return { ok: true, data: { items: [comment('c2', 'secondo commento'), comment('c3', 'terzo commento')], next_cursor: 'c3' } }
      firstPageCalls += 1
      if (firstPageCalls === 1) {
        return { ok: true, data: { items: [comment('c1', 'primo commento', 'running'), comment('c2', 'secondo commento')], next_cursor: 'c2' } }
      }
      return { ok: true, data: { items: [comment('c1', 'primo aggiornato'), comment('c4', 'quarto commento')], next_cursor: 'c2' } }
    }

    render(<CommentsPage />)
    await flush()
    expect(screen.getByText('primo commento')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Carica altri' }))
    await flush()
    expect(screen.getByText('terzo commento')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Aggiorna' }))
    await flush()

    // La pagina 2 resta, la prima pagina si aggiorna e i nuovi si aggiungono senza duplicati.
    expect(screen.getByText('terzo commento')).toBeTruthy()
    expect(screen.getByText('primo aggiornato')).toBeTruthy()
    expect(screen.getByText('quarto commento')).toBeTruthy()
    expect(screen.queryByText('primo commento')).toBeNull()
    expect(screen.getAllByText('secondo commento')).toHaveLength(1)
  })

  it('senza pagine extra riallinea lista e cursore alla prima pagina', async () => {
    let firstPageCalls = 0
    route = () => {
      firstPageCalls += 1
      if (firstPageCalls === 1) {
        return { ok: true, data: { items: [comment('c1', 'primo commento', 'running'), comment('c2', 'secondo commento')], next_cursor: 'c2' } }
      }
      // La prima pagina si è accorciata: niente più pagine.
      return { ok: true, data: { items: [comment('c1', 'primo aggiornato')], next_cursor: null } }
    }

    render(<CommentsPage />)
    await flush()
    expect(screen.getByRole('button', { name: 'Carica altri' })).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Aggiorna' }))
    await flush()

    expect(screen.queryByText('secondo commento')).toBeNull()
    expect(screen.getByText('primo aggiornato')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Carica altri' })).toBeNull()
  })

  it('non avvia un refresh silenzioso mentre «Carica altri» è in volo', async () => {
    const page2 = deferred<any>()
    route = (url) => {
      if (url.includes('cursor=')) return page2.promise
      return { ok: true, data: { items: [comment('c1', 'primo commento', 'running')], next_cursor: 'c2' } }
    }

    render(<CommentsPage />)
    await flush()

    fireEvent.click(screen.getByRole('button', { name: 'Carica altri' }))
    await flush()
    const callsWhileLoading = fetchMock.mock.calls.length

    fireEvent.click(screen.getByRole('button', { name: 'Aggiorna' }))
    await flush()
    expect(fetchMock.mock.calls.length).toBe(callsWhileLoading)

    await act(async () => {
      page2.resolve({ ok: true, data: { items: [comment('c3', 'terzo commento')], next_cursor: null } })
    })
    await flush()
    expect(screen.getByText('terzo commento')).toBeTruthy()
  })
})
