# Contratto metadati video Notion per script, agenti e GUI (IME-9, T5)

Questo documento definisce il confine tra le tre superfici che leggono e scrivono il DB Notion «Metadati Video (YouTube/Drive)». Lo schema v2 è stato confermato il 12/12/2026: `Video ID` e `Stato Pubblicazione` aggiunti, gruppi semantici di `Stato Monetizzazione` corretti.

## Chi ha già implementato cosa

| Parte | Stato | Riferimento |
|---|---|---|
| Adapter Python + mapping + integrazione audit/apply (T2/T3) | BackendBot, PR #151 (`feat/notion-adapter-ime9-t2t3`) | `notion_client.py`, `notion_mapping.py`, `tests/test_notion_client*.py`, `tests/test_notion_sync_integration.py` |
| Endpoint GUI, vista Video e contatori dashboard (T4/T6) | FrontendBot, PR #150 (`feat/gui-videos-notion`) | `web/src/app/api/gui/videos/*`, `web/src/app/(dashboard)/videos/page.tsx`, `web/src/lib/notion-video.ts`, `web/src/lib/video-model.ts` |
| Contratto condiviso per gli agenti (T5) e aggiornamento analisi (T7) | Tuttofare, questa PR | questo file e il documento in Shared |

Le PR #150 e #151 non sono mergiate in questo documento: il contratto descrive il comportamento atteso, non uno stato di produzione.

## Chiave e campi

- **Chiave tecnica:** `Video ID` (rich_text). L'upsert deve cercare per questo valore, non per `Name`.
- `Name` è il titolo leggibile della pagina: `notion_mapping.build_record_name(channel, when, title)`.
- `Canale`: lo slug del repo (`channel_a`, `channel_b`) va convertito con `channel_to_notion`/`notion_to_channel`: il DB usa i nomi configurati in CHANNELS_CONFIG.
- `Lingua`: conversione con `language_to_notion` (`it` → `IT`, `multi` → `MULTI`).
- `Stato Pubblicazione`: `draft`, `proposed`, `approved`, `scheduled`, `published`, `failed` → valori Notion (`Bozza`, `Proposto`, `Approvato`, `Programmato`, `Pubblicato`, `Fallito`) secondo `publish_status_for`.
- Campi **editoriali** (titolo, descrizione, tag, lingua, note): Notion è la fonte che vince (`notion_client.apply_editorial_overrides`).
- Stati **operativi** (approvazione, retry, claim KV, audit): il repo è la fonte che vince; Notion è una copia di lettura, non comanda azioni.

## Funzioni da usare (lato Python)

```python
from notion_client import is_configured, sync_proposal, apply_editorial_overrides
from notion_mapping import channel_to_notion, language_to_notion, publish_status_for

if is_configured():
    sync_proposal(proposal, outcomes=outcomes)   # best-effort: non blocca il publish
```

`NOTION_TOKEN` e `NOTION_DATABASE_ID` abilitano le chiamate reali. Nei test si usa un transport in memoria: nessuna chiamata di rete. Nessun secret nei log, nei documenti o nei messaggi.

## Responsabilità degli agenti

| Agente | Campi di competenza | Azione |
|---|---|---|
| MusicBot | `Titolo YouTube`, `Descrizione`, `Tag`, `Lingua` | scrive prima della generazione e rilegge con `apply_editorial_overrides` prima di riscrivere |
| SocialBot | `Link YouTube`, `Link Drive`, `Data Pubblicazione`, `Data Programmazione`, `Stato Pubblicazione` | chiama `sync_proposal` dopo publish/programmazione |
| DistroBot | `Stato Monetizzazione`, `Note` | aggiorna solo questi campi quando arriva lo stato dalla distribuzione |
| TrendBot | `Tag`, `Lingua`, `Note` | arricchisce tag e lingua senza toccare gli stati operativi |

Regola comune: ogni agente scrive **solo i propri campi**; per gli altri legge e conserva il valore presente. Se Notion non è configurato o non risponde, l'agente continua con i JSON locali e segnala il mancato sync senza interrompere il flusso.

## GUI

La GUI (PR #150) parte in **sola lettura**: endpoint `GET /api/gui/videos`, `/api/gui/videos/[id]` e `/api/gui/videos/stats`, con filtri per canale e stato. Le modifiche editoriali restano in Notion finché non serve una UI di scrittura con controllo dei conflitti.

## Verifica

- Test Python: `notion_client`, `notion_mapping`, integrazione sync Drive audit/apply (PR #151).
- Test web: `video-model.test.ts`, `videos-routes.test.ts` (PR #150).
- Verifica finale: CI verde su entrambe le PR, poi merge solo con ok del proprietario.
