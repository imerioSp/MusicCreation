import { test, expect } from '@playwright/test'

test('login page renders', async ({ page }) => {
  await page.goto('/login')
  await expect(page.getByText('MusicCreation GUI')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Entra' })).toBeVisible()
})

test('unauthenticated dashboard redirects to login', async ({ page }) => {
  await page.goto('/dashboard')
  await expect(page).toHaveURL(/\/login/)
})

const adminPassword = process.env.E2E_ADMIN_PASSWORD

test.describe('sessione scaduta', () => {
  test('401 su un’azione: dialogo di re-login, dati conservati e ripresa', async ({ page, context }) => {
    // Non saltare in silenzio: senza password il test di sessione non è
    // verificabile e la suite E2E deve dirlo apertamente.
    expect(adminPassword, 'E2E_ADMIN_PASSWORD non impostata: impossibile testare login e sessione').toBeTruthy()
    await page.goto('/login')
    await page.getByLabel('Password').fill(adminPassword!)
    await page.getByRole('button', { name: 'Entra' }).click()
    await page.waitForURL('**/dashboard')

    await page.goto('/comments')
    await page.getByRole('searchbox', { name: 'Cerca nei commenti' }).fill('test')
    // Cookie presente ma sessione non valida: il middleware lascia passare,
    // l'API risponde 401 come a una sessione davvero scaduta.
    const origin = new URL(process.env.E2E_BASE_URL || 'http://localhost:3000').origin
    await context.addCookies([{ name: 'mc_gui_session', value: 'sessione-scaduta', url: origin }])
    await page.getByRole('button', { name: 'Cerca', exact: true }).click()

    const dialog = page.getByRole('dialog')
    await expect(dialog).toContainText('Sessione scaduta')
    await expect(dialog.getByLabel('Password')).toBeFocused()
    // La ricerca inserita resta nella pagina sotto il dialogo.
    await expect(page.getByRole('searchbox', { name: 'Cerca nei commenti' })).toHaveValue('test')

    await dialog.getByLabel('Password').fill(adminPassword!)
    await dialog.getByRole('button', { name: 'Accedi' }).click()
    await expect(dialog).toHaveCount(0)
    await expect(page.getByRole('status')).toContainText('Sessione rinnovata')
    await expect(page.getByRole('searchbox', { name: 'Cerca nei commenti' })).toHaveValue('test')
  })
})
