import { defineConfig } from '@playwright/test'

const baseURL = process.env.E2E_BASE_URL || 'http://localhost:3000'

export default defineConfig({
  testDir: './tests/e2e',
  timeout: 30000,
  use: { baseURL, headless: true },
  // Avvia il server da solo quando non ne esiste già uno (in CI il server è
  // avviato prima di Playwright, quindi viene riusato). Se E2E_BASE_URL punta
  // a un ambiente esterno non avviamo nulla.
  webServer: process.env.E2E_BASE_URL
    ? undefined
    : {
        command: process.env.CI ? 'npm run start' : 'npm run dev',
        url: `${baseURL}/login`,
        reuseExistingServer: true,
        timeout: 120_000,
      },
  reporter: 'list',
})
