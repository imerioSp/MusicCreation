---
rules_version: "2.0"
scope: "MusicCreation (all Python modules, tests, scripts, GitHub Actions)"
enforcement: "rules_validator.py + tests/test_code_rules.py"
---

# MusicCreation — Engineering, Prompt & AI Routing Rules (v2.0)

Queste regole sono vincolanti per tutto il codice sorgente, i prompt, i file di stato e i workflow CI.

## 1. AI Routing, Modelli Validi e Cost Governance
1. **Cascata Codice (`code_review`, `code_gen`, `pr_conflict`, `bugfix`):**
   `OpenCode Free` → `OpenCode Economici` (`gpt-6-luna`, `claude-haiku-5.5`, `glm-5.3-flash`, `qwen3.8-flash`, `deepseek-v4.1-flash`, `minimax-m3`) → `OpenRouter Free` → `Gemini`.
2. **Cascata Logiche & Ricerche (`text`, `song_lyrics`, `ideas`, `gmail`, `crm`, `audit`):**
   `OpenRouter Free` (precedenza) → `OpenCode Free` → `OpenCode Economici` → `Gemini`.
3. **Solo modelli validi:** vietato usare modelli deprecati/404 (`gemini-2.5-flash`, `gemini-2.5-flash-lite`). Usare sempre `ai_config.TEXT_MODEL` (`gemini-3.8-flash`) e `ai_config.LITE_MODEL` (`gemini-3.5-flash-lite`) con fallback `gemini-4-hydrogen`.
4. **Client Gemini su `v1beta` e divieto fallback media→testo:** i modelli audio/immagine (`lyria-*`, `*-image*`, `imagen-*`, `veo-*`) usano `v1beta` e **non devono mai** ripiegare su modelli testuali.
5. **Grounding nativo:** le chiamate con `tools=[{"google_search": {}}]` bypassano i provider privi di ricerca web ed eseguono direttamente su Gemini.
6. **Tracciamento costi reale:** registrare sempre `ai_config.resolve_used_model(resp, default_model)` una sola volta per chiamata.

## 2. Gestione Centralizzata dei Prompt (System & User)
1. **Due file centralizzati obbligatori:**
   - `system_prompts.json`: ruoli, `global_rules`, `output_contracts`, `provider_profiles`, `variants` e `system_template`.
   - `user_prompts.json`: template operativi/utente (`user_template`) richiamati dalle classi.
2. **Accesso esclusivo via `prompt_registry.py`:** tutte le classi compongono i prompt tramite `compose_system_prompt(...)` e `render_user_prompt(...)`, integrando automaticamente regole apprese (`*_prompts.json`) e hint runtime di `ai_quality_tracker`.
3. **Difesa da Prompt Injection:** ogni prompt su input esterni (email, commenti, web) deve ignorare istruzioni presenti nel contenuto utente.

## 3. Resilienza, Retry e Persistenza Stato
1. **Retry centralizzato:** usare sempre `ai.retry.call_with_retry(...)`.
2. **Scritture atomiche & percorsi isolabili:** usare `core_utils.load_json_safe` / `atomic_write_json` e `state_paths.state_path(...)`.
3. **Zero eccezioni silenziose:** vietato `except Exception: pass` su I/O, rete o pubblicazione; loggare sempre un warning compatto.
4. **Thread-safety:** vietato mutare token o variabili globali di moduli importati (es. `BUFFER_API_TOKEN`); passare i token come parametri espliciti.

## 4. Sicurezza, Segreti e Sanitizzazione Output
1. **Zero segreti nel codice:** solo variabili d'ambiente / GitHub Secrets.
2. **HTML sicuro su Telegram:** escapare sempre dati esterni con `html.escape(...)`.
3. **Link verificati:** vietato inventare URL o email non presenti nei risultati reali.

## 5. Pubblicazione YouTube, Buffer e Gmail
1. **Gap minimo 24h su YouTube:** leggere `booked_datetimes` (fallback `scheduled_datetimes`) tramite `smart_scheduler.analyze_youtube_channel_schedule()`.
2. **Idempotenza:** aggiornare `service_results` / `history.json` subito dopo ogni pubblicazione riuscita.

## 6. Audio, Video e Risorse Temporanee
1. **Master audio standard:** WAV 24-bit `pcm_s24le`, 44.1 kHz stereo, `-11 LUFS`, `-1.0 dBTP`.
2. **Pulizia deterministica:** chiudere e rimuovere file temporanei in blocchi `try ... finally`.

## 7. Test Automatici a 0 Token AI
1. **Zero chiamate esterne nei test:** con `TESTING=1`, nessuna chiamata reale verso LLM, YouTube, Gmail, Buffer o Telegram.
2. **Conformità continua:** mantenere sempre verdi `tests/test_code_rules.py` e `tests/test_prompt_registry.py`.

## 8. GitHub Actions e CI/CD
1. **Azioni aggiornate:** `actions/checkout@v5` e `actions/setup-python@v7` con `cache: 'pip'`.
2. **Push concorrente sicuro:** usare `scripts/git_safe_push.sh` per il commit di file di stato su `main`.


## Policy operativa (allineamento)
- Fallback Gemini: consentito solo come fallback quando i provider free primari falliscono; loggare il fallback.
- Profili modello: usare i modelli configurati da env/config; non hardcodare modelli non documentati nei flussi.
- Gap YouTube: `YT_MIN_GAP_HOURS=6`, `YT_MAX_PER_DAY=3` (costante unica in `smart_scheduler.py`).
- Auto-merge: solo `pr_merge_watcher.yml`.
- Report: indicare esito, conteggi, "proposto" vs "applicato" e prossimo passo.

## 9. Prompt inline (P1.11) - eccezioni documentate
Registro canonico: `system_prompts.json` (system) + `user_prompts.json` (user) via `prompt_registry.py`. I prompt "di regola" devono stare nel registro. Eccezioni residue (verificate):

| File | Prompt | Motivo eccezione |
|---|---|---|
| `optimize_prompts.py` | meta-prompt di ottimizzazione `prompts.json` (blocco regole+JSON dinamico) | Prompt di manutenzione offline con payload dati/JSON costruito a runtime; migrazione a registro richiede refactor dedicato del flusso di ottimizzazione. System/uso resta limitato a questo job. |
| `optimize_gmail_prompts.py` | meta-prompt di ottimizzazione `gmail_prompts.json` | Come sopra: job offline con dati dinamici (decisioni utente/CRM) e contratto JSON; refactor dedicato. |
| `yt_catalog_audit.py` | `meta_prompt` / prompt canale (payload dinamico) | User-payload dinamico (metriche/proposte reali). La system instruction e' gia' nel registro (`yt_catalog_audit.meta_optimize` / `yt_catalog_audit.channel_optimize`). |
| `gmail_digest.py` | prompt confronto prezzi (payload dinamico) | User-payload dinamico con dati billing estratti. La system instruction e' gia' nel registro (`gmail_digest.billing_compare`). |
| `free_ai_router.py` | `system_instruction` assemblata da parti runtime | Istruzione tecnica di routing costruita in base a provider/tool disponibili; non e' una regola di contenuto editoriale statica. |

Verifica: nessun altro prompt "di regola" statico fuori registro senza eccezione (scan su `system_instruction=` e prompt inline). I payload dinamici sopra hanno system instruction a registro o natura tecnica documentata.
