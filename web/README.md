# MusicCreation GUI

GUI admin Next.js (App Router + TS) per MusicCreation.

## Setup locale
1. `cp .env.example .env` e imposta `DATABASE_URL`, `GUI_SESSION_SECRET`, `GUI_ADMIN_PASSWORD_HASH`, `BOT_API_BASE_URL`, `INTERNAL_API_SECRET`.
2. `npm install`
3. `npx prisma migrate deploy`
4. `npm run dev`

## Note
- Source of truth operativa: JSON repo + GitHub Actions (bot Python). DB = sessioni/audit/cache.
- Bridge server-to-server verso endpoint Python interni `/api/internal/*` protetti da `INTERNAL_API_SECRET`.
- Nessun secret in repo/log/UI.
- Deploy consigliato: secondo progetto Vercel (root `web/`) stesso repo, bot Python invariato.
