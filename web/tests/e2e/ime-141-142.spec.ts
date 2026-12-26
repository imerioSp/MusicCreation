import { test, expect, type Page } from '@playwright/test'

/**
 * E2E mirati di IME-141 e IME-142 sulla GUI.
 * Le API di commenti e proposte sono mockate nella pagina: servono solo
 * il server Next e una sessione admin valida (PostgreSQL in CI).
 */

const adminPassword = process.env.E2E_ADMIN_PASSWORD

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Password').fill(adminPassword!)
  const responsePromise = page.waitForResponse(
    (response) => response.url().includes('/api/gui/auth/login') && response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Entra' }).click()
  const response = await responsePromise
  expect(response.ok()).toBe(true)
  await page.waitForURL('**/dashboard')
}

test.describe.configure({ mode: 'serial' })

test.describe('IME-141 e IME-142', () => {
  // Non saltare in silenzio: senza password i test di login non sono
  // verificabili e la suite E2E deve fallire apertamente.
  test.beforeAll(() => {
    if (!adminPassword) throw new Error('E2E_ADMIN_PASSWORD non impostata: impossibile testare login e sessione')
  })

  test('IME-142: lo stato Parziale compare nel dettaglio e nello stepper', async ({ page }) => {
    await login(page)

    await page.route('**/api/gui/**', (route) => {
      const { pathname } = new URL(route.request().url())
      if (pathname === '/api/gui/social/proposals') {
        return route.fulfill({
          json: {
            ok: true,
            data: {
              items: [
                {
                  id: 'p-parziale',
                  title: 'Video parziale',
                  status: 'partial',
                  platform: 'youtube',
                  eligible_platforms: ['youtube', 'tiktok'],
                  last_outcomes: { youtube: 'OK', tiktok: 'errore: token scaduto' },
                  date: '2026-12-14T10:00:00Z',
                },
              ],
            },
          },
        })
      }
      return route.fulfill({ json: { ok: true, data: { items: [] } } })
    })

    await page.goto('/proposals')
    await page.getByText('Video parziale').first().click()

    const drawer = page.getByRole('dialog').filter({ hasText: 'Video parziale' }).first()
    await expect(drawer).toBeVisible()

    const stepper = drawer.getByRole('list', { name: 'Stato della proposta' })
    await expect(stepper).toBeVisible()
    await expect(stepper.getByRole('listitem')).toHaveCount(3)
    await expect(stepper.getByRole('listitem').nth(0)).toContainText('In attesa')
    await expect(stepper.getByRole('listitem').nth(1)).toContainText('Approvata')
    await expect(stepper.getByRole('listitem').nth(2)).toContainText('Parziale')
    await expect(stepper.locator('[aria-current="step"]')).toContainText('Parziale')

    // Badge di stato e riepilogo delle piattaforme, oltre allo stepper.
    await expect(drawer).toContainText('Parziale (1 di 2)')
    await expect(drawer.getByText('Parziale', { exact: true }).first()).toBeVisible()
  })

  test('IME-141: 401 su un’azione, bozza e selezione conservate dopo il re-login', async ({ page }) => {
    // Due login reali (iniziale e re-login) più il caricamento delle pagine: in CI
    // il limite di 30s è stretto e il test è andato in timeout a intermittenza.
    test.setTimeout(90_000)
    await login(page)

    let approveCalls = 0
    await page.route('**/api/gui/**', (route) => {
      const { pathname } = new URL(route.request().url())
      // Il re-login è reale: lascia passare l'endpoint di autenticazione.
      if (pathname === '/api/gui/auth/login') return route.fallback()

      if (pathname === '/api/gui/comments/c1/approve') {
        approveCalls += 1
        return route.fulfill({ status: 401, json: { ok: false, error: 'unauthorized' } })
      }
      if (pathname === '/api/gui/comments/c1/draft') {
        return route.fulfill({ json: { ok: true, data: { tone: 'auto' } } })
      }
      if (pathname === '/api/gui/comments/c1') {
        return route.fulfill({
          json: {
            ok: true,
            data: {
              id: 'c1',
              author: 'Mario Rossi',
              platform: 'youtube',
              status: 'pending',
              original_comment: 'Bel video, come si chiama la traccia?',
              reply_text: '',
              tone: 'auto',
            },
          },
        })
      }
      if (pathname === '/api/gui/comments') {
        return route.fulfill({
          json: {
            ok: true,
            data: {
              items: [
                {
                  id: 'c1',
                  author: 'Mario Rossi',
                  platform: 'youtube',
                  status: 'pending',
                  original_comment: 'Bel video, come si chiama la traccia?',
                },
              ],
              next_cursor: null,
            },
          },
        })
      }
      return route.fulfill({ json: { ok: true, data: { items: [] } } })
    })

    await page.goto('/comments')
    await page.getByText('Mario Rossi').first().click()

    const textarea = page.getByLabel('Testo della risposta')
    await expect(textarea).toBeVisible()
    const draft = 'Bozza importantissima da non perdere'
    await textarea.fill(draft)

    await page.getByRole('button', { name: 'Approva e avvia invio' }).click()
    await page.getByRole('button', { name: 'Approva e invia' }).click()

    const dialog = page.getByRole('dialog').filter({ hasText: 'Sessione scaduta' })
    await expect(dialog).toBeVisible()
    expect(approveCalls).toBe(1)

    // Il 401 non azzera la bozza né la selezione.
    await expect(textarea).toHaveValue(draft)
    await expect(page.getByText('Mario Rossi').first()).toBeVisible()

    await dialog.getByLabel('Password').fill(adminPassword!)
    const relogin = page.waitForResponse(
      (response) => response.url().includes('/api/gui/auth/login') && response.request().method() === 'POST',
    )
    await dialog.getByRole('button', { name: 'Accedi' }).click()
    expect((await relogin).ok()).toBe(true)

    await expect(dialog).toHaveCount(0)
    await expect(page.getByRole('status')).toContainText('Sessione rinnovata')
    await expect(textarea).toHaveValue(draft)
  })
})
