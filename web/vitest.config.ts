import { defineConfig } from 'vitest/config'
import path from 'path'
export default defineConfig({
  oxc: { jsx: { runtime: 'automatic' } },
  test: {
    environment: 'node',
    // Sotto carico parallelo in CI alcuni test jsdom superavano i 5s pur
    // passando da soli (IME-319): il timeout è una guardia, non una logica.
    testTimeout: 15_000,
    include: ['tests/unit/**/*.test.{ts,tsx}'],
    setupFiles: ['./tests/setup.ts'],
  },
  resolve: { alias: { '@': path.resolve(__dirname, './src') } },
})
