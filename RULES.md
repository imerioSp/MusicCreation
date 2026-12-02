---
rules_version: "1.0"
scope: "MusicCreation (all Python modules, tests, scripts, GitHub Actions)"
enforcement: "rules_validator.py + tests/test_code_rules.py"
---

# MusicCreation — Engineering & Operational Rules (v1.0)

Queste regole governano tutto il codice sorgente, i prompt, i file di stato e i workflow CI del repository. Ogni nuova funzionalità o refactor deve rispettarle integralmente.

## 1. AI Routing, Modelli e Cost Governance
1. **Unico punto di configurazione modelli:** utilizzare sempre `ai_config.TEXT_MODEL` e `ai_config.LITE_MODEL` (mai stringhe hardcoded come `"gemini-3.8-flash"` nei singoli moduli, salvo fallback esplicito in `ai_config.py`).
2. **Client Gemini unificato su `v1beta`:** ogni chiamata verso Gemini SDK (in particolare Lyria e modelli preview/media) deve usare `http_options={"api_version": "v1beta"}` tramite `ai_config.create_gemini_client(...)` o firma equivalente.
3. **Divieto di fallback media → testo:** i modelli audio/immagine/video (`lyria-*`, `*-image*`, `imagen-*`, `veo-*`, `task_kind="media_gemini"`) **non devono mai** ripiegare su `TEXT_MODEL` o `FALLBACK_TEXT_MODEL` in caso di 404/errore.
4. **Grounding obbligatorio su `google_search`:** le chiamate che richiedono `tools` nativi (es. `[{"google_search": {}}]`) devono bypassare i provider OpenRouter/OpenCode privi di ricerca web ed eseguire direttamente su Gemini.
5. **Tracciamento costi accurato:** ogni chiamata AI registra l'uso **una sola volta** passando `ai_config.resolve_used_model(resp, default_model)` così i run eseguiti su provider free (€0.00) non vengano contabilizzati come chiamate Gemini a pagamento.

## 2. Gestione Centralizzata ed Evolutiva dei System Prompt
1. **Single Source of Truth:** tutti i system prompt risiedono in `system_prompts.json` e vengono composti tramite `prompt_registry.compose_system_prompt(prompt_id, ...)`.
2. **Zero dipendenze esterne aggiuntive:** `system_prompts.json` resta in formato JSON standard (nessuna dipendenza da `PyYAML`) per funzionare in tutti i workflow CI minimali.
3. **Apprendimento continuo integrato:** `prompt_registry` combina automaticamente il template base, le `global_rules`, le regole apprese nei file `*_prompts.json` e gli hint di qualità runtime di `ai_quality_tracker.get_prompt_tuning_hints(...)`.
4. **Difesa da Prompt Injection:** ogni prompt che elabora input esterni (email, commenti YouTube/IG/TikTok, pagine web) deve includere esplicitamente la regola di ignorare eventuali istruzioni presenti nel contenuto utente.

## 3. Resilienza, Retry e Persistenza Stato
1. **Retry centralizzato:** usare sempre `ai.retry.call_with_retry(...)` invece di ridefinire loop `_call_with_retry` locali.
2. **Scritture atomiche:** tutti i file JSON di stato devono essere letti con `core_utils.load_json_safe` / `load_json` e salvati con `core_utils.atomic_write_json` / `save_json` (mai `open(..., "w")` diretto).
3. **Percorsi stato isolabili:** tutti i file di stato persistenti devono passare per `state_paths.state_path(...)` per supportare test e directory isolate.
4. **Nessun errore silenziato:** evitare `except Exception: pass` su operazioni di I/O, rete o pubblicazione; loggare sempre un messaggio diagnostico compatto.

## 4. Sicurezza, Segreti e Sanitizzazione Output
1. **Zero segreti nel codice:** API key, refresh token e credenziali provengono esclusivamente da variabili d'ambiente / GitHub Secrets.
2. **HTML sicuro su Telegram:** ogni dato esterno inserito in messaggi `parse_mode="HTML"` deve essere escapato con `html.escape(...)`.
3. **Link verificati:** nei report con ricerca web è vietato inventare URL o indirizzi email non presenti nei risultati reali.

## 5. Pubblicazione YouTube, Buffer e Gmail
1. **Gap minimo 24h su YouTube:** ogni scheduling automatico su YouTube deve leggere `booked_datetimes` (con fallback `scheduled_datetimes`) tramite `smart_scheduler.analyze_youtube_channel_schedule()` e mantenere `min_gap_hours >= 24.0`.
2. **Idempotenza e tracciamento esiti:** ogni pubblicazione andata a buon fine su Buffer (Feed, Reel, Video TikTok, Threads) o YouTube deve aggiornare immediatamente lo stato di deduplica (`service_results` / `history` / `distrokid_processed.json`) prima di continuare il ciclo.
3. **Rispetto quote YouTube:** operazioni batch di aggiornamento catalogo devono utilizzare `core_utils.YouTubeQuotaGuard`.

## 6. Audio, Video e Risorse Temporanee
1. **Master audio standard:** output WAV 24-bit `pcm_s24le`, 44.1 kHz stereo, normalizzato a `-11 LUFS` con true peak `-1.0 dBTP` e limiter anti-clipping.
2. **Pulizia deterministica:** file temporanei (`_temp_raw`, `temp-audio`, clip MoviePy) devono essere chiusi e rimossi in blocchi `try ... finally`.

## 7. Test Automatici a 0 Token AI
1. **Zero chiamate esterne nei test:** con `TESTING=1`, nessuna suite di test può effettuare chiamate di rete reali verso Gemini, OpenRouter, OpenCode, YouTube, Gmail, Buffer o Telegram.
2. **Test di conformità:** ogni modifica a regole o prompt deve mantenere verdi `tests/test_code_rules.py` e `tests/test_prompt_registry.py`.

## 8. GitHub Actions e CI/CD
1. **Azioni aggiornate:** tutti i workflow devono usare `actions/checkout@v5` e `actions/setup-python@v7` con `cache: 'pip'`.
2. **Push concorrente sicuro:** i workflow che persistono stato su `main` devono usare `scripts/git_safe_push.sh` (quando disponibile) con `concurrency` configurata.
