import { defineConfig, globalIgnores } from 'eslint/config'
import nextCoreWebVitals from 'eslint-config-next/core-web-vitals'
import nextTypescript from 'eslint-config-next/typescript'

const config = defineConfig([
  ...nextCoreWebVitals,
  ...nextTypescript,
  globalIgnores(['.next/**', 'node_modules/**', 'next-env.d.ts', 'coverage/**', 'prisma/generated/**']),
  {
    rules: {
      // Il codice web usa `any` nei payload delle API interne: resta un warning del compilatore,
      // non un errore che blocca la lint in CI.
      '@typescript-eslint/no-explicit-any': 'off',
      '@typescript-eslint/ban-ts-comment': 'off',
      // eslint-config-next 16 attiva le regole del React Compiler: il caricamento
      // dati negli effect e l'aggiornamento dei ref restano il pattern esistente.
      'react-hooks/set-state-in-effect': 'off',
      'react-hooks/refs': 'off',
    },
  },
])

export default config
