# Fase 2 · Contratto backend/API (redesign dashboard)

Perimetro: solo backend/API. Nessuna modifica alla UI, nessun invio reale nuovo.
La GUI Next.js in `web/` fa da ponte verso il bridge interno Python
(`vercel_bot/api/internal_api.py`), che resta l'unica implementazione della logica.

## 1. Inbox commenti

Riusa `pending_comment_replies.json` (prodotto da `comments_monitor.py`) e il
workflow esistente `send_comment_reply.yml` (`send_comment_reply.py`). Nessuna
logica di classificazione o di invio è stata riscritta.

| Metodo | Percorso GUI | Percorso interno |
|---|---|---|
| GET | `/api/gui/comments` | `/api/internal/comments` |
| GET | `/api/gui/comments/:id` | `/api/internal/comments/:id` |
| POST | `/api/gui/comments/:id/:action` | `/api/internal/comments/:id/:action` |

Filtri lista (query string, tutti opzionali): `platform`, `channel`,
`category`, `status`, `from`, `to`, `q`, `cursor`, `limit`.
`from`/`to` accettano ISO o epoch; `to` con sola data include tutto il giorno.
Risposta: `{ ok, data: { items, total, limit, next_cursor, has_more } }`.

Azioni ammesse (`action`):

| Azione | Effetto | Stati di partenza |
|---|---|---|
| `draft` | salva `reply_text` (e `tone` opzionale) e porta lo stato a `draft` | pending, draft, error, failed |
| `approve` | porta lo stato ad `approved` e lancia il job di invio esistente | pending, draft, error, failed |
| `ignore` | porta lo stato a `discarded` | qualsiasi tranne sent |
| `spam` | porta lo stato a `spam` | qualsiasi |

Idempotenza: la chiave naturale è `comment id + azione` (per `draft` anche il
testo). Ripetere la stessa azione restituisce `already: true`; `approve` usa un
claim atomico (KV, fallback in-process) e non può lanciare due invii.
Ogni azione scrive un evento in `audit_log` (`action`, `from`, `to`,
`request_id`, `detail`), visibile nel dettaglio e nella cronologia.

### 1.1 Contratto del tono sulla bozza

**Metodo e path**

```http
POST /api/gui/comments/:id/draft
Content-Type: application/json
```

**Body**

```json
{ "reply_text": "Grazie mille, felice che ti piaccia!", "tone": "amichevole" }
```

| Campo | Tipo | Obbligatorio | Note |
|---|---|---|---|
| `reply_text` | string | sì | 1..1000 caratteri dopo il trim |
| `tone` | string | no | uno di `auto`, `amichevole`, `professionale`, `ironico`, `entusiasta`; omesso = mantiene il tono salvato (default `auto`) |

L'elenco canonico è `COMMENT_TONES` in `web/src/lib/comments-model.ts`, da passare
a `ToneSelector` come `options`; il backend usa la stessa lista in
`_COMMENT_TONES`.

**Risposte**

```json
// 200: bozza salvata
{ "ok": true, "data": { "id": "c_1", "action": "draft", "status": "draft", "from_status": "pending", "already": false, "tone": "amichevole" } }

// 200: stesso testo e stesso tono già salvati
{ "ok": true, "data": { "id": "c_1", "action": "draft", "status": "draft", "from_status": "draft", "already": true, "tone": "amichevole" } }
```

| Errore | HTTP | Quando |
|---|---|---|
| `unauthorized` | 401 | sessione admin assente o scaduta |
| `invalid_body` | 400 | `reply_text` vuoto/oltre 1000 o `tone` fuori elenco (validazione rotta GUI) |
| `missing_reply_text` | 400 | `reply_text` assente o vuoto lato backend |
| `reply_text_too_long` | 400 | oltre 1000 caratteri lato backend |
| `invalid_tone:<valore>` | 400 | tono non ammesso lato backend |
| `invalid_state:approved` / `invalid_state:sent` | 409 | la bozza non è più modificabile |
| `not_found` | 404 | commento inesistente |
| `upstream_error` | 502 | bridge interno non raggiungibile o errore GitHub |

Idempotenza: chiave naturale `comment id + reply_text + tono effettivo`; la
seconda chiamata identica non riscrive il repository e risponde
`already: true`. Lo stesso testo con un tono diverso è una modifica nuova.
Il dettaglio (`GET /api/gui/comments/:id`) e la lista espongono `tone`
(`auto` per i record storici senza tono).

`approve` tiene traccia dell'invio in `send_state`: `dispatching` alla
mutazione, `dispatched` dopo il dispatch riuscito, `error` se fallisce (in quel
caso lo stato precedente viene ripristinato). Un commento `approved` con
`send_state=error` (o `dispatching` scaduto dopo 15 minuti) può essere
approvato di nuovo in modo controllato: l'evento è `approve_retry`. Un
`approved` già `dispatched` resta un no-op `already:true`. `ignore` è rifiutato
con 409 su un commento `sent`.

`approve` per i commenti significa "approva e avvia il job di invio": è l'unica
azione che può produrre un invio, tramite il workflow già esistente. I test
mockano sempre il dispatch e non toccano YouTube/TikTok/Instagram.

## 2. Rimanda in approvazione

`POST /api/internal/social/proposals/:id/reapprove` e
`POST /api/internal/youtube/proposals/:kind/:id/reapprove` (ponte GUI già
esistente) accettano ora un body opzionale:

```json
{ "note": "caption corretta, ripubblicare" }
```

Stati ammessi: `ignored`, `rejected`, `discarded`, `error`, `failed`, `partial`,
`applied_with_errors`. Una proposta già `pending` è un no-op e risponde
`already: true`, senza mutare il repository.
La nota (max 500 caratteri) finisce in `reapproved_note` e nel campo `detail`
dell'evento `reapprove` di `audit_log`; i bridge GUI social/YouTube la validano e
la inoltrano al backend.

Se la proposta porta esiti di un tentativo precedente (`partial`,
`applied_with_errors` o comunque `last_outcomes`/`platform_attempts` valorizzati),
il rimando li sposta in `previous_attempts` (ultime 10 voci, con stato di
provenienza e nota) e azzera i campi attivi: il retry successivo ragiona solo
sull'esecuzione corrente e non salta piattaforme per esiti vecchi (decisione
IME-144 #4, D-13).

### Ripubblica (B-04)

`POST /api/internal/social/proposals/:id/republish` e
`POST /api/internal/youtube/proposals/:kind/:id/republish` duplicano una
proposta già pubblicata (`applied`/`sent`) in una nuova proposta `pending`.
Non è un rimando: l'originale resta pubblicata e in sola lettura.

```json
{ "confirm": true }
```

La conferma esplicita è obbligatoria (`confirmation_required` senza).
L'idempotenza è garantita dal legame `republished_to` sull'originale: un secondo
invio restituisce lo stesso duplicato con `already: true`, senza crearne un
altro. Il duplicato non eredita esiti, tentativi né audit log, e ha un
`dedup_key` distinto.

## 3. "Approva e invia": verità dell'etichetta

L'approvazione di una mail cambia solo lo stato: l'invio vero lo fa il job
successivo. L'etichetta nella GUI è quindi **"Approva (invio al prossimo job)"**
(`web/src/lib/actions.ts`) e l'anteprima di conferma lo ripete. Nessun invio
reale è stato aggiunto in questa PR.

Per le proposte social/YouTube `approve`/`apply` invece lancia subito il
workflow di apply esistente, e per i commenti lancia `send_comment_reply.yml`:
in entrambi i casi è la stessa semantica del flusso Telegram, non una nuova.

## 4. Retry di pubblicazione per piattaforma

`POST .../:id/retry` con body opzionale `{ "platforms": ["tiktok"] }`:

- seleziona solo le piattaforme non ancora riuscite (`last_outcomes` / 
  `platform_attempts` non `OK`) e non già in corso;
- restituisce `platforms` ritentate e `skipped_platforms` saltate;
- il dispatch riceve ora `platforms` tra gli input, così il workflow può
  limitarsi alle piattaforme scelte;
- per YouTube audit resta `apply_mode` (`thumb` / `meta` / `all`) derivato
  dalle piattaforme;
- `apply_social_audit.yml` passa `RETRY_PLATFORMS` a `social_apply.py`, che
  salta la proposta se la sua piattaforma non è tra quelle richieste.
- se non resta nulla da ritentare (tutte le piattaforme già riuscite) la
  risposta è `409 no_candidates`, con stato e audit invariati e nessun job
  creato; un retry richiesto mentre un invio è già in corso resta un no-op
  `already: true`.
- se il dispatch fallisce, le piattaforme marcate `dispatching` tornano a
  `error` con il motivo leggibile (es. `invio non riuscito (HTTP 500)`) e un
  evento `retry_failed` in audit: la proposta non resta bloccata e il retry è
  possibile subito. Se il ripristino dello stato non riesce, la risposta è
  `dispatch_failed_state_pending:<status>` e invita ad attendere.

## 5. Cursor e archivio

Il parametro `cursor` era accettato dal ponte GUI ma ignorato dal Python: ogni
richiesta restituiva la testa della lista. Ora `_paginate()` in
`internal_api.py`:

- decodifica il cursor opaco (offset nella lista già filtrata e ordinata);
- restituisce `next_cursor` e `has_more`;
- un cursor non valido torna alla prima pagina;
- il vecchio tetto fisso di 200 elementi sull'archivio non nasconde più le
  proposte passate: si pagina l'intera lista con `limit` massimo 200.

Endpoint con paginazione e filtri: commenti, proposte social, proposte YouTube
(schedule/playlist/audit), idee musicali, release e curatori.

Dimensione pagina predefinita: **200** per gli endpoint legacy (social, YouTube,
release, curatori), che prima del cursor restituivano fino a 200 elementi senza
paginazione, così i bridge esistenti non perdono dati. **50** per le liste nuove
o già paginabili (commenti, idee musicali). `limit` esplicito resta onorato fino
a 200; per leggere oltre si usa `next_cursor`.

## 6. Release F4: stato per piattaforma e idempotenza

`POST /api/internal/releases/:id/launch` è protetto da un claim atomico per
release (KV con fallback in-process, 10 minuti = timeout del workflow): un
doppio lancio non crea due workflow e risponde `already: true`.

Il launcher persiste in `history.json`:

- `release_status`: `published` (tutte le piattaforme ok), `partial` (alcune
  ok, alcune in errore) o `error` (nessuna riuscita);
- `release_platforms`: esito per piattaforma (`youtube`, `youtube_short`,
  `instagram`, `tiktok`, `threads`, `buffer`) con `state` (`ok`/`error`),
  `detail` e `at`;
- `release_updated_at`.

`release_launched_at` viene scritto solo quando tutto è riuscito. Su una release
`partial` il retry salta le piattaforme già `ok`, così non si ripubblicano.
`GET /api/internal/releases` espone questi campi per la GUI.

## 7. Azioni multiple e "Rigenera" bozza

### Bulk (B-01)

Due endpoint distinti, stesso limite di **20 id unici** per richiesta
(`_BULK_MAX`; i duplicati vengono rimossi e non contano):

- `POST /api/internal/social/proposals/bulk` per le proposte social;
- `POST /api/internal/youtube/proposals/:kind/bulk` per le proposte YouTube,
  con `kind` = `audit`, `schedule` o `playlist`.

**Social** (`{action, ids, confirm}`): azioni `apply`, `ignore`, `reapprove`.
`confirm: true` è obbligatorio.

**YouTube** (`{action, ids}`): azioni `apply` e `ignore`. La conferma avviene
nella GUI (SafeAction), quindi `confirm` è facoltativo; un `confirm: false`
esplicito viene comunque rifiutato. La risposta è:

```json
{ "ok": true, "applied": 1, "ignored": 0, "action": "apply",
  "requested": 2, "results": [{ "id": "y1", "ok": true, "already": false,
  "status": "approved", "error": null }] }
```

`applied`/`ignored` contano solo gli item riusciti; `requested` è il numero di
id unici. Per ogni id `results` riporta `ok`, `already`, `status` ed `error`:
un errore su un item non ferma gli altri.

Errori di validazione (400): `unknown_kind`, `unknown_action`, `missing_ids`,
`too_many_ids:20`, `confirmation_required`. Un id la cui proposta ha
`action: delete` non viene applicato dal bulk (`requires_single_confirm:delete`
nel risultato): l'eliminazione passa solo dal flusso dedicato a doppia
conferma. "Assegna" non è incluso: non esiste ancora un campo assegnatario nel
contratto delle proposte.

**Idempotenza e ordine dispatch/stato.** Ogni item riusa la funzione singola.
Per `apply` il workflow viene inviato *prima* di marcare la proposta come
`approved`: se la scrittura dello stato fallisce, il risultato è
`dispatched_but_state_update_failed: ...`, il claim resta `dispatch_done` e un
retry completa lo stato senza un secondo dispatch. Con il KV configurato
(Upstash/Vercel) il claim è atomico e condiviso tra istanze; senza KV il
fallback è in memoria per processo, quindi due richieste concorrenti su
istanze diverse possono inviare due volte. In produzione va configurato il KV.

### Rigenera bozza (B-02)

`POST /api/internal/comments/:id/regenerate` con `{ "confirm": true }` marca il
commento con `regenerate_requested` e avvia il workflow del monitor commenti.
Il monitor rigenera la bozza con lo stesso valutatore SMM, archivia la vecchia
in `previous_drafts` (ultime 10) e azzera il flag. Se la valutazione non produce
testo, la vecchia bozza resta e il motivo finisce in `regenerate_error`.
La richiesta è idempotente: finché il flag è presente un secondo invio risponde
`already: true` senza un nuovo dispatch. Massimo 5 rigenerazioni per run.

## 8. Test

```bash
python3 -m pytest -q tests/test_internal_api_fase2.py \
  tests/test_internal_api_retry_reapprove.py \
  tests/test_internal_api_hardening.py \
  tests/test_internal_api_bulk_regenerate.py \
  tests/test_comments_monitor.py
cd web && npx vitest run tests/unit/comments-routes.test.ts && npx tsc --noEmit
```

Tutti i test usano mock: nessuna chiamata reale a piattaforme, Notion o Buffer.
