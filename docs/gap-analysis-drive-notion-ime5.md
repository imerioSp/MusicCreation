# Gap analysis funzionale: documenti Drive/Notion vs repository (IME-5)

Data: 2026-12-12 · Base: `main` @ `4a5cb23` · Autore: Tuttofare

## Perché esiste

La pagina Notion «MusicCreation — Documentazione di progetto» è il riferimento dichiarato al posto della cartella Drive. Le sue pagine feature riportano `Stato: completed`, un solo `File coinvolti` e link ai documenti Google originali. I documenti Drive, però, contengono solo attività (`Stato: completed`, nome file, `Patch proposta`/`Nessuna patch`) e nessun criterio funzionale verificabile. Questa analisi corregge le affermazioni non supportate e elenca i gap reali rispetto al codice presente nel repo.

Fonti controllate: pagina hub e 6 pagine feature su Notion, 23 documenti Google nella cartella Drive, tree e test del repo a `4a5cb23`.

## Metodo

1. Lettura hub Notion e pagine di contesto/feature (connettore Notion).
2. Lettura dei documenti Google originali via connettore Drive (`text/plain`).
3. Confronto con il codice sul branch `main` aggiornato, con evidenza `file:riga`.
4. Ogni voce è classificata come **verificata**, **parziale** o **errata**.

## Risultato per feature

| Feature (pagina Notion) | Dichiarazione Notion/Drive | Realtà nel repo (`4a5cb23`) | Verdetto |
|---|---|---|---|
| drivesocial Telegram | `completed`, `drive_social_apply.py` | `drive_social_apply.py:321-472` (apply) + `drive_social_audit.py:125-289,437-632` (audit, proposte, keyboard Telegram); test dedicati in `tests/test_drive_social_apply_*.py`, `tests/test_drive_social_audit*.py` | **Parziale**: il file dichiarato esiste, ma la feature copre almeno due moduli e test; la pagina non descrive il flusso proposta → conferma → apply |
| Monitoraggio Budget & Costi AI | `completed`, `ai_usage_log.json` | `ai_quality_tracker.py:541-713` contiene `AIUsageTracker`, `AIBudgetExceeded`, soglie e blocco cron; `free_ai_router.py:1573-1889` implementa il cascade con budget temporale; `tests/test_ai_budget_monitor.py` copre il comportamento | **Errata**: il file dichiarato è un dato runtime, non l'implementazione; la logica è in due moduli Python |
| Motore Predittivo Retention Short | `completed`, `shorts_retention_engine.py` | `shorts_retention_engine.py` (800 righe): BPM, timeline liriche, loop a beat, overlay; `tests/test_short_retention_engine.py` assente, coperto da `tests/test_audio_video_variants.py` e `tests/test_optimize_prompts.py` | **Parziale**: modulo presente; «predittivo» non è dimostrato da alcun modello/score nel codice: è un motore di editing, non di previsione |
| Dashboard Analytics | `completed`, `analytics/dashboard.py` | `analytics/dashboard.py:23-264` (`AnalyticsDashboard`) + `tests/test_analytics_dashboard.py`; la GUI Next.js in `web/` è un progetto separato rispetto a questa pagina | **Verificata** con precisazione: la pagina parla del modulo Python, non della dashboard web |
| Gestione Fallimenti Flussi AI | `completed`, `ai/retry.py` | `ai/retry.py:59-103` (`call_with_retry`) più circuit breaker in `free_ai_router.py:279-330` e health adjustment `:407-445` | **Parziale**: il retry c'è, la gestione fallimenti è distribuita; la pagina non cita il circuit breaker |
| Full Security Scan | `completed`, `n/d`, 1 finding, PR #109 aperta | Storico PR superato (#144, #147, #148); il finding storico è stato chiuso da IME-7 su `main` (SSRF Drive, auth fail-closed, secret webhook) con test dedicati | **Errata**: «PR #109 aperta» è obsoleta; «1 finding» senza contesto è fuorviante |

## Gap da colmare

- **GAP-01 (docs, chiuso in questa PR):** le pagine Notion non riportano i moduli reali e non distinguono «implementato» da «documentato». Aggiornate in Notion con file e funzioni verificabili e con lo stato dei PR.
- **GAP-02 (docs, chiuso in questa PR):** il repo non aveva un punto di verifica dei documenti. Aggiunto `docs/gap-analysis-drive-notion-ime5.md` e `tests/test_gap_analysis_docs.py`, che fallisce se i percorsi citati spariscono o se ricompaiono riferimenti a PR chiuse.
- **GAP-03 (aperto, propose):** i documenti Google originali non contengono criteri di accettazione. Servono user story verificabili per ogni feature, da scrivere in Notion prima di nuove implementazioni.
- **GAP-04 (aperto, propose):** la pagina «Motore Predittivo Retention Short» andrebbe rinominata o ridedinita: il codice fa editing sincronizzato, non previsione di retention.
- **GAP-05 (aperto, propose):** la dashboard web (`web/`) non è citata nella pagina Analytics; va aggiunta come superficie separata con il suo contratto API.

## Cosa NON è un gap

- La sostituzione di Drive con Notion come archivio dei documenti di progetto è già avvenuta: l'hub Notion esiste e punta ai documenti Google storici.
- Le feature elencate non sono da riscrivere: il codice c'è e i test passano. Il problema è la documentazione, non l'implementazione.

## Collegamenti

- Issue Linear: [IME-5](https://linear.app/imeriosp/issue/IME-5/gap-analysis-funzionale-vs-repo-drive-notion)
- Hub Notion: https://app.notion.com/p/42d020b356088194a6cdebf740bcf03d
- Cartella Drive: https://drive.google.com/drive/folders/18QOvhcciRSdYT1WrTMrJaFjmKnTv_7o5
