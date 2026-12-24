// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest'

const nav = vi.hoisted(() => ({ push: vi.fn() }))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: nav.push }), usePathname: () => '/dashboard' }))

import { fireEvent, render, screen } from '@testing-library/react'
import { SearchBox } from '@/components/SearchBox'

function submit(query: string, scope?: string) {
  render(<SearchBox />)
  if (scope) fireEvent.change(screen.getByRole('combobox', { name: 'Cerca in' }), { target: { value: scope } })
  fireEvent.change(screen.getByRole('searchbox', { name: /Cerca commenti/ }), { target: { value: query } })
  fireEvent.submit(screen.getByRole('search'))
}

describe('SearchBox', () => {
  beforeEach(() => nav.push.mockClear())

  it('parte dall’ambito Video e naviga anche con query vuota (pulisce la ricerca)', () => {
    submit('')
    expect(screen.getByRole('searchbox')).toHaveProperty('placeholder', 'Cerca nei video…')
    expect(nav.push).toHaveBeenCalledWith('/videos')
  })

  it('porta la query nell’URL dell’ambito scelto, codificata e senza spazi esterni', () => {
    submit('  a b&c  ', 'comments')
    expect(nav.push).toHaveBeenCalledWith('/comments?q=a%20b%26c')
  })

  it('cambiando ambito aggiorna placeholder e nome accessibile del bottone', () => {
    render(<SearchBox />)
    const select = screen.getByRole('combobox', { name: 'Cerca in' })
    expect(screen.getByRole('button', { name: 'Cerca nei video' })).toBeTruthy()

    fireEvent.change(select, { target: { value: 'proposals' } })

    expect(screen.getByRole('searchbox')).toHaveProperty('placeholder', 'Cerca nelle proposte…')
    expect(screen.getByRole('button', { name: 'Cerca nelle proposte' })).toBeTruthy()
  })
})
