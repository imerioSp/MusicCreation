# MusicCreation GUI

GUI admin Next.js (App Router + TS) per MusicCreation.

## Setup locale
1. `cp .env.example .env` e imposta `DATABASE_URL`, `GUI_ADMIN_PASSWORD_HASH`, `BOT_API_BASE_URL`, `INTERNAL_API_SECRET`. Per la vista Video servono anche `NOTION_TOKEN` e `NOTION_DATABASE_ID` (sola lettura; nessun valore nel repo).
2. `npm install`
3. `npx prisma migrate deploy`
4. `npm run dev`

## Note
- Source of truth operativa: JSON repo + GitHub Actions (bot Python). DB = sessioni/audit/cache.
- Bridge server-to-server verso endpoint Python interni `/api/internal/*` protetti da `INTERNAL_API_SECRET`.
- Nessun secret in repo/log/UI.
- Deploy consigliato: secondo progetto Vercel (root `web/`) stesso repo, bot Python invariato.

## Design system (fase 2, PR frontend 1)
- Token del mockup approvato in `src/app/globals.css` (`--mc-*`), esposti a Tailwind come colori `mc-*` in `tailwind.config.ts`.
- Componenti base in `src/components/ui/`: `Button`/`IconButton`, `StatusBadge`, `PlatformBadge`, `KpiCard`, `CommentCard`, `ProposalRow`, `ConfirmSheet`, `Modal`, `Drawer`, `Toast`/`ToastRegion`, `EmptyState`, `ErrorState`, `Skeleton`, `FilterBar`, `Tabs`, `Timeline`, `ToneSelector`.
- La mappa stati tecnici → etichette utente vive solo in `src/lib/status.ts`: nessuna vista mostra uno stato grezzo.
- Shell responsive in `src/components/Shell.tsx`: sidebar estesa ≥1280 px, a icone 1024–1279 px, drawer sotto 1024 px, bottom nav sotto 768 px, topbar con `<input type="search">` (`SearchBox`).
- Finché non esistono le pagine Commenti/Proposte (PR 2), la ricerca globale apre la lista Video, l'unica con ricerca lato server già disponibile.
- Vuoto, errore e caricamento sono componenti distinti (`EmptyState`, `ErrorState`, `SkeletonList`).

## PR 2 frontend (Inbox Commenti + Proposte)
- `/comments`: inbox con tab per stato, filtri (piattaforma, canale, categoria, periodo, ricerca), paginazione a cursor, dettaglio con commento originale, editor della risposta, azioni sicure (`Salva bozza`, `Approva e avvia invio`, `Ignora`, `Spam`) e cronologia. Su schermo stretto il dettaglio è un drawer.
- `/proposals`: coda unica da Social, YouTube, Mail e Musica con filtri per stato, ricerca e archivio (stati terminali nascosti di default, errori sempre visibili). Il dettaglio riusa `ActionBar` per approvare, ignorare, rimandare in approvazione (con nota) o riprovare la pubblicazione.
- Le azioni per piattaforma restano quelle del backend esistente: nessun invio reale viene eseguito dai test (solo mock).
- `web/src/lib/comments-model.ts` e `web/src/lib/proposals-model.ts` contengono la logica pura testata con vitest.

## CI (`.github/workflows/web_gui_ci.yml`)
La CI web usa un service container PostgreSQL 16 (utente `user`, password `pass`, database `musiccreation`, porta 5432) e, dopo `npm install` e `prisma generate`, esegue `prisma migrate deploy` prima di unit test, build ed E2E. Così le pagine protette e le query Prisma girano su uno schema reale e il workflow non resta rosso per un database assente.

Per riprodurre la CI in locale serve un PostgreSQL raggiungibile (o `docker run -e POSTGRES_USER=user -e POSTGRES_PASSWORD=pass -e POSTGRES_DB=musiccreation -p 5432:5432 postgres:16`), poi `npx prisma migrate deploy` con `DATABASE_URL=postgresql://user:pass@localhost:5432/musiccreation?schema=public`.

## Configurazione di deploy

- `BOT_API_BASE_URL` è obbligatorio: non esiste un URL predefinito e, se manca, la dashboard mostra un errore di configurazione senza inviare il segreto.
- Canali: `NEXT_PUBLIC_CHANNELS` (o `CHANNELS_CONFIG`), stesso JSON di `channels.example.json`. Solo nome e alias finiscono nel bundle. Il valore è incorporato in build: dopo una modifica serve un nuovo deploy.
- Opzionali: `NEXT_PUBLIC_DEFAULT_GENRE`, `NEXT_PUBLIC_DEFAULT_MARKET`.
