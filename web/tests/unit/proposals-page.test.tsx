// @vitest-environment jsdom
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const nav = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn(), search: '' }))
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: nav.push, replace: nav.replace, refresh: nav.refresh }),
  useSearchParams: () => new URLSearchParams(nav.search),
  usePathname: () => '/proposals',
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

import ProposalsPage from '@/app/(dashboard)/proposals/page'

type Deferred<T> = { promise: Promise<T>; resolve: (value: T) => void }
function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

const proposal = (id: string, title: string, status = 'pending') => ({
  id,
  title,
  status,
  channel: 'channel_a',
  eligible_platforms: ['tiktok'],
  created_at: '2026-12-10T10:00:00Z',
})

/** Lascia girare promise e aggiornamenti di stato di React. */
async function flush() {
  await act(async () => {
    for (let i = 0; i < 8; i += 1) await Promise.resolve()
  })
}

describe('pagina proposte: refresh silenzioso', () => {
  let social: (url: string) => any
  let fetchMock: ReturnType<typeof vi.fn>

  beforeEach(() => {
    nav.search = ''
    social = () => ({ ok: true, data: {} })
    fetchMock = vi.fn(async (input: any) => {
      const url = String(input)
      const payload = url.includes('/api/gui/social/proposals') ? social(url) : { ok: true, data: {} }
      return { json: async () => payload }
    })
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('conserva le pagine aperte con «Carica altri»', async () => {
    social = (url) => {
      if (url.includes('cursor=s2')) return { ok: true, data: { items: [proposal('x1', 'Proposta pagina 2')], next_cursor: 's3' } }
      return { ok: true, data: { items: [proposal('p1', 'Proposta prima pagina')], next_cursor: 's2' } }
    }

    render(<ProposalsPage />)
    await flush()
    expect(screen.getByText('Proposta prima pagina')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Carica altri' }))
    await flush()
    expect(screen.getByText('Proposta pagina 2')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Aggiorna' }))
    await flush()

    expect(screen.getByText('Proposta prima pagina')).toBeTruthy()
    expect(screen.getByText('Proposta pagina 2')).toBeTruthy()
  })

  it('una sorgente in errore nel silent conserva il suo cursore', async () => {
    let broken = false
    social = (url) => {
      if (url.includes('cursor=s2')) return { ok: true, data: { items: [proposal('x1', 'Proposta pagina 2')], next_cursor: null } }
      if (broken) return { ok: false, error: 'boom' }
      return { ok: true, data: { items: [proposal('p1', 'Proposta prima pagina')], next_cursor: 's2' } }
    }

    render(<ProposalsPage />)
    await flush()
    expect(screen.getByRole('button', { name: 'Carica altri' })).toBeTruthy()

    broken = true
    fireEvent.click(screen.getByRole('button', { name: 'Aggiorna' }))
    await flush()

    // La spec fallita non perde il cursore: «Carica altri» resta disponibile.
    expect(screen.getByRole('button', { name: 'Carica altri' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Carica altri' }))
    await flush()
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('cursor=s2'))).toBe(true)
    expect(screen.getByText('Proposta pagina 2')).toBeTruthy()
  })

  it('il silent non mostra lo skeleton né svuota la lista', async () => {
    const pending = deferred<any>()
    let firstPageCalls = 0
    social = () => {
      firstPageCalls += 1
      if (firstPageCalls === 1) return { ok: true, data: { items: [proposal('p1', 'Proposta prima pagina')], next_cursor: 's2' } }
      return pending.promise
    }

    render(<ProposalsPage />)
    await flush()

    fireEvent.click(screen.getByRole('button', { name: 'Aggiorna' }))
    await flush()

    expect(screen.queryByText('Caricamento in corso…')).toBeNull()
    expect(screen.getByText('Proposta prima pagina')).toBeTruthy()

    await act(async () => {
      pending.resolve({ ok: true, data: { items: [proposal('p1', 'Proposta aggiornata')], next_cursor: 's2' } })
    })
    await flush()
    expect(screen.getByText('Proposta aggiornata')).toBeTruthy()
  })

  it('dopo un cambio filtri il silent non riporta elementi della vista precedente', async () => {
    social = (url) => {
      if (url.includes('cursor=s2')) return { ok: true, data: { items: [proposal('x1', 'Proposta pagina 2')], next_cursor: 's3' } }
      return { ok: true, data: { items: [proposal('p1', 'Proposta prima pagina')], next_cursor: 's2' } }
    }

    render(<ProposalsPage />)
    await flush()
    fireEvent.click(screen.getByRole('button', { name: 'Carica altri' }))
    await flush()
    expect(screen.getByText('Proposta pagina 2')).toBeTruthy()

    // Cambio filtro: la lista riparte dalla prima pagina e le pagine extra si azzerano.
    fireEvent.click(screen.getByRole('tab', { name: 'Social' }))
    await flush()
    expect(screen.queryByText('Proposta pagina 2')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Aggiorna' }))
    await flush()
    expect(screen.queryByText('Proposta pagina 2')).toBeNull()
    expect(screen.getByText('Proposta prima pagina')).toBeTruthy()
  })

  it('non avvia un refresh silenzioso mentre «Carica altri» è in volo', async () => {
    const page2 = deferred<any>()
    social = (url) => {
      if (url.includes('cursor=s2')) return page2.promise
      return { ok: true, data: { items: [proposal('p1', 'Proposta prima pagina')], next_cursor: 's2' } }
    }

    render(<ProposalsPage />)
    await flush()

    fireEvent.click(screen.getByRole('button', { name: 'Carica altri' }))
    await flush()
    const callsWhileLoading = fetchMock.mock.calls.length

    fireEvent.click(screen.getByRole('button', { name: 'Aggiorna' }))
    await flush()
    expect(fetchMock.mock.calls.length).toBe(callsWhileLoading)

    await act(async () => {
      page2.resolve({ ok: true, data: { items: [proposal('x1', 'Proposta pagina 2')], next_cursor: null } })
    })
    await flush()
    expect(screen.getByText('Proposta pagina 2')).toBeTruthy()
    expect(screen.queryByText('Caricamento…')).toBeNull()
  })

  it('una proposta eliminata oltre la prima pagina sparisce al refresh silenzioso', async () => {
    let deleted = false
    social = (url) => {
      if (url.includes('cursor=s2')) {
        return deleted
          ? { ok: true, data: { items: [], next_cursor: null } }
          : { ok: true, data: { items: [proposal('x1', 'Proposta pagina 2')], next_cursor: 's3' } }
      }
      return { ok: true, data: { items: [proposal('p1', 'Proposta prima pagina')], next_cursor: 's2' } }
    }

    render(<ProposalsPage />)
    await flush()
    fireEvent.click(screen.getByRole('button', { name: 'Carica altri' }))
    await flush()
    expect(screen.getByText('Proposta pagina 2')).toBeTruthy()

    // La proposta è sparita dal backend: il silent rifetcha la pagina extra e la pota.
    deleted = true
    fireEvent.click(screen.getByRole('button', { name: 'Aggiorna' }))
    await flush()
    expect(screen.getByText('Proposta prima pagina')).toBeTruthy()
    expect(screen.queryByText('Proposta pagina 2')).toBeNull()
  })

  it('una pagina extra non ricompare dopo cambio filtri e ritorno', async () => {
    social = (url) => {
      if (url.includes('cursor=s2')) return { ok: true, data: { items: [proposal('x1', 'Proposta pagina 2')], next_cursor: 's3' } }
      return { ok: true, data: { items: [proposal('p1', 'Proposta prima pagina')], next_cursor: 's2' } }
    }

    render(<ProposalsPage />)
    await flush()
    fireEvent.click(screen.getByRole('button', { name: 'Carica altri' }))
    await flush()
    expect(screen.getByText('Proposta pagina 2')).toBeTruthy()

    // Cambio tab e ritorno: il cursore della pagina extra non deve sopravvivere,
    // altrimenti il silent successivo la rifetcherebbe e la rimetterebbe in lista.
    fireEvent.click(screen.getByRole('tab', { name: 'Social' }))
    await flush()
    fireEvent.click(screen.getByRole('tab', { name: 'Tutte' }))
    await flush()
    fireEvent.click(screen.getByRole('button', { name: 'Aggiorna' }))
    await flush()

    expect(screen.getByText('Proposta prima pagina')).toBeTruthy()
    expect(screen.queryByText('Proposta pagina 2')).toBeNull()
  })
})

describe('pagina proposte: azioni bulk YouTube', () => {
  const yt = (id: string, title: string) => ({ id, title, status: 'pending', channel: 'channel_a', created_at: '2026-12-10T10:00:00Z' })
  let youtubeItems: ReturnType<typeof yt>[]
  let bulkResponse: any
  let fetchMock: ReturnType<typeof vi.fn>

  beforeEach(() => {
    nav.search = ''
    youtubeItems = [yt('y1', 'Titolo uno'), yt('y2', 'Titolo due')]
    bulkResponse = { ok: true, data: { ok: true, applied: 2, ignored: 0, requested: 2 } }
    fetchMock = vi.fn(async (input: any) => {
      const url = String(input)
      const payload = url.includes('/api/gui/youtube/proposals/bulk')
        ? bulkResponse
        : url.includes('/api/gui/youtube/proposals')
          ? { ok: true, data: { items: youtubeItems } }
          : { ok: true, data: {} }
      return { json: async () => payload }
    })
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  const bulkCalls = () =>
    fetchMock.mock.calls
      .filter(([url]) => String(url).includes('/api/gui/youtube/proposals/bulk'))
      .map(([, init]) => JSON.parse(String(init.body)))

  it('invia gli id visibili e mostra gli esiti reali', async () => {
    render(<ProposalsPage />)
    await flush()
    fireEvent.click(screen.getByRole('tab', { name: 'YouTube' }))
    await flush()
    fireEvent.click(screen.getByRole('button', { name: 'Approva tutte (2)' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText(/Titolo uno/)).toBeTruthy()
    expect(within(dialog).getByText(/Titolo due/)).toBeTruthy()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approva tutte' }))
    await flush()

    expect(bulkCalls()).toEqual([{ action: 'apply', ids: ['y1', 'y2'] }])
    expect(screen.getByText('Proposte approvate: 2.')).toBeTruthy()
  })

  it('usa applied/requested quando il servizio ne gestisce solo alcune', async () => {
    bulkResponse = { ok: true, data: { ok: true, applied: 1, ignored: 0, requested: 2 } }
    render(<ProposalsPage />)
    await flush()
    fireEvent.click(screen.getByRole('tab', { name: 'YouTube' }))
    await flush()
    fireEvent.click(screen.getByRole('button', { name: 'Approva tutte (2)' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Approva tutte' }))
    await flush()

    expect(screen.getByText('Proposte approvate: 1 su 2. 1 non gestite: riprova.')).toBeTruthy()
  })

  it('mostra l’esito parziale quando il servizio fallisce a metà', async () => {
    bulkResponse = { ok: true, data: { ok: false, error: 'upstream_timeout', applied: 1, ignored: 0, requested: 2 } }
    render(<ProposalsPage />)
    await flush()
    fireEvent.click(screen.getByRole('tab', { name: 'YouTube' }))
    await flush()
    fireEvent.click(screen.getByRole('button', { name: 'Approva tutte (2)' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Approva tutte' }))
    await flush()

    expect(screen.getByText(/Proposte approvate: 1 su 2/)).toBeTruthy()
  })

  it('limita il bulk alle proposte che passano i filtri della lista', async () => {
    nav.search = 'q=Titolo uno'
    render(<ProposalsPage />)
    await flush()
    fireEvent.click(screen.getByRole('tab', { name: 'YouTube' }))
    await flush()
    fireEvent.click(screen.getByRole('button', { name: 'Approva tutte (1)' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Approva tutte' }))
    await flush()

    expect(bulkCalls()).toEqual([{ action: 'apply', ids: ['y1'] }])
  })
})
