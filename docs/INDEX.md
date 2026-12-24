# Indice della documentazione e dei moduli

## Documenti

| File | Contenuto |
|---|---|
| [`../README.md`](../README.md) | Panoramica, architettura, quickstart, configurazione. |
| [`CONFIGURAZIONE.md`](CONFIGURAZIONE.md) | Inventario delle variabili d'ambiente lette dal codice. |
| [`../SECURITY.md`](../SECURITY.md) | Segnalazione vulnerabilità e gestione dei segreti. |
| [`fase2-backend-api.md`](fase2-backend-api.md) | API backend della dashboard. |
| [`notion-video-contract.md`](notion-video-contract.md) | Contratto dei video Notion. |

## Mappa dei moduli Python (radice)

### Generazione e pubblicazione

- `main.py`: entrypoint principale.
- `generate_ideas.py`, `prompt_registry.py`, `prompt_adapter.py`, `prompt_evolution.py`: idee e prompt.
- `audio_video_variants.py`, `lyric_visualizer.py`, `shorts_retention_engine.py`: asset audio/video.
- `release_links.py`, `smart_release_launcher.py`, `youtube_spotify_sync.py`: release e sincronizzazione piattaforme.

### YouTube

- `yt_analytics_client.py`, `yt_description.py`, `yt_monetization.py`: dati canale, descrizioni, monetizzazione.
- `yt_audit_common.py`, `yt_catalog_audit.py`, `yt_catalog_apply.py`: audit e apply del catalogo.
- `yt_playlist_audit.py`, `yt_playlist_apply.py`, `yt_schedule_audit.py`, `yt_schedule_apply.py`, `yt_launch_express_check.py`: playlist, schedulazione, check di lancio.

### Social, Drive e Buffer

- `drive_social_audit.py`, `drive_social_apply.py`: audit e apply Drive/social.
- `social_audit.py`, `social_apply.py`: proposte social.
- `buffer_spotify_relaunch.py`, `notify_buffer.py`: Buffer e rilancio Spotify.
- `scheduled_posts_audit.py`, `scheduled_posts_apply.py`: coda e applicazione post.

### Gmail, commenti e abbonamenti

- `gmail_accounts.py`: configurazione centralizzata degli account (nessun indirizzo reale nel codice).
- `gmail_digest.py`: digest, estrazione email, proposte.
- `send_curator_email.py`, `mark_gmail_read.py`, `unsubscribe_service.py`, `curator_crm.py`: invio, lettura, disiscrizioni, CRM curatori.
- `comments_monitor.py`, `send_comment_reply.py`: commenti e risposte.
- `subscriptions_tracker.py`, `weekly_pulse.py`: abbonamenti e riepilogo settimanale.
- `distrokid_releases.py`: release DistroKid.

### Infrastruttura, AI e utilità

- `ai_config.py`, `free_ai_router.py`, `usage_tracker.py`, `ai_quality_tracker.py`: client AI, routing, costi e qualità.
- `core_utils.py`, `state_paths.py`, `rules_validator.py`: utilità condivise e percorsi di stato.
- `smart_scheduler.py`, `audit_cooldown.py`, `trend_sources.py`: scheduling, cooldown, trend.
- `notion_client.py`, `notion_mapping.py`: integrazione Notion.
- `opencode_reviewer.py`, `opencode_review_utils.py`: review automatica delle PR.
- `pr_conflict_resolver.py`, `pr_merge_watcher.py`: gestione PR e conflitti.
- `translate_song_autonomous.py`, `optimize_prompts.py`, `optimize_gmail_prompts.py`: traduzioni e ottimizzazione prompt.

### Cartelle

- `.github/workflows/`: automazioni GitHub Actions.
- `ai/`: helper di retry e sicurezza per i modelli.
- `gmail/`: parsing e notifiche Gmail.
- `scripts/`: utility operative (push sicuro, merge stato, seed stato, verifica OAuth).
- `tests/`: suite pytest.
- `web/`: dashboard Next.js/TypeScript/Prisma.

## File di stato

Gli JSON di stato sono runtime. Per `subscriptions.json` e `distrokid_processed.json` il repository traccia solo gli esempi `*.example.json`; i file reali sono ignorati da git. Usa `python scripts/init_state_files.py <file>` per crearli da un esempio.
