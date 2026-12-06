import { test, expect } from '@playwright/test'
test('login page renders', async ({ page }) => { await page.goto('/login'); await expect(page.getByText('MusicCreation GUI')).toBeVisible(); await expect(page.getByRole('button', { name: 'Entra' })).toBeVisible() })
test('unauthenticated dashboard redirects to login', async ({ page }) => { await page.goto('/dashboard'); await expect(page).toHaveURL(/\/login/) })
