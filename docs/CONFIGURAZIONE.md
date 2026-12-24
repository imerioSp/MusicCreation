# Configurazione

Inventario generato dal codice e dai workflow. Le variabili segrete non vanno mai committate: usa Secrets GitHub o Vercel.

## Percorso core

| Variabile | Segreta | A cosa serve |
|---|---|---|
| `GOOGLE_API_KEY` | sì | Chiave Gemini: necessaria per il percorso tema -> brano (Lyria, testi, cover). Non serve con --audio. |
| `ARTIST_NAME` | no | Nome artista mostrato su video e miniature. Vuoto = canale A. |
| `USER_PROMPT_INPUT` | no | Tema del brano (in alternativa all'argomento di main.py). |
| `USER_GENRE_INPUT` | no | Genere musicale. |
| `MARKET` | no | Mercato/lingua di riferimento. |
| `YT_CLIENT_ID` | no | OAuth YouTube: serve solo per --upload. |
| `YT_CLIENT_SECRET` | sì | OAuth YouTube: serve solo per --upload. |
| `YT_REFRESH_TOKEN_CHANNEL_A` | sì | Refresh token del canale A (solo per --upload). |

## Canali

I due profili si chiamano `channel_a` (principale) e `channel_b`. Nomi, alias, hashtag e suffisso dei secret si impostano con `CHANNELS_CONFIG` (esempio in `channels.example.json`). Nei workflow, `CHANNEL_A_SECRET_SUFFIX` e `CHANNEL_B_SECRET_SUFFIX` permettono di riusare secret con un altro suffisso; `GMAIL_LEGACY_SECRET_1..4` e `GMAIL_TOKEN_ENV_ALIASES` coprono i nomi storici dei token Gmail.

## Stato privato

I file con dati di terzi (email, iscrizioni, commenti, curatori) non stanno nel repository del codice. Crea un repository privato e imposta `STATE_REPO` e `STATE_REPO_TOKEN`: i workflow leggono e scrivono lì con `scripts/state_repo.py`. Senza `STATE_REPO`, in un repository pubblico lo stato non viene salvato.

## Automazioni e sicurezza

- I workflow che toccano stato o account partono solo con la variabile `ENABLE_AUTOMATION_WORKFLOWS=true`.
- Artifact dei brani: solo con `UPLOAD_OUTPUT_ARTIFACTS=true`.
- Merge automatico: spento; richiede `PR_MERGE_ALLOWED_AUTHORS` o `PR_MERGE_ALLOWED_LABELS`. Applicazione automatica delle proposte: `OPENCODE_AUTO_APPLY=1`.
- Il gate `scripts/pii_gate.py` rifiuta email reali e i termini di `PII_DENYLIST`.

## Tutte le variabili

| Variabile | Gruppo | Segreta | Prima occorrenza |
|---|---|---|---|
| `AI_MONTHLY_BUDGET_EUR` | AI | no | `usage_tracker.py:163` |
| `AI_QUALITY_TRACKER_FORCE` | AI | no | `ai_quality_tracker.py:58` |
| `AI_TEST_USE_META_MUSE` | AI | no | `scripts/ai_smoke_test.py:47` |
| `AI_USAGE_TELEGRAM_NOTIFY` | AI | no | `usage_tracker.py:176` |
| `CLOUDFLARE_AI_BASE_URL` | AI | no | `free_ai_router.py:130` |
| `CLOUDFLARE_IMAGE_MODEL` | AI | no | `free_ai_router.py:147` |
| `EVOLUTION_TEXT_MODEL` | AI | no | `prompt_evolution.py:24` |
| `FREE_AI_BREAKER_IN_TEST` | AI | no | `free_ai_router.py:373` |
| `FREE_AI_CIRCUIT_COOLDOWN_SEC` | AI | no | `free_ai_router.py:399` |
| `FREE_AI_CIRCUIT_THRESHOLD` | AI | no | `free_ai_router.py:400` |
| `FREE_AI_DISCOVERY_TTL_SEC` | AI | no | `free_ai_router.py:583` |
| `FREE_AI_EXPLORE_PROB` | AI | no | `free_ai_router.py:712` |
| `FREE_AI_FREE_TIMEOUT_SEC` | AI | no | `free_ai_router.py:1981` |
| `FREE_AI_PAID_TIMEOUT_SEC` | AI | no | `free_ai_router.py:1982` |
| `FREE_AI_ROUTER_ALLOW_HTTP` | AI | no | `free_ai_router.py:476` |
| `FREE_AI_ROUTER_ENABLED` | AI | no | `free_ai_router.py:458` |
| `GEMINI_API_KEY` | AI | sì | `opencode_reviewer.py:839` |
| `GEMINI_AUDIO_COST_USD` | AI | no | `usage_tracker.py:72` |
| `GEMINI_CACHED_PER_1M` | AI | no | `usage_tracker.py:62` |
| `GEMINI_IMAGE_COST_USD` | AI | no | `usage_tracker.py:70` |
| `GEMINI_INPUT_PER_1M` | AI | no | `usage_tracker.py:60` |
| `GEMINI_LITE_MODEL` | AI | no | `ai_config.py:53` |
| `GEMINI_OUTPUT_PER_1M` | AI | no | `usage_tracker.py:61` |
| `GEMINI_SEARCH_COST_USD` | AI | no | `usage_tracker.py:74` |
| `GEMINI_TEXT_MODEL` | AI | no | `ai_config.py:52` |
| `GOOGLE_API_KEY` | AI | sì | `ai_config.py:207` |
| `IMAGE_MODEL_OVERRIDE` | AI | no | `main.py:59` |
| `META_API_KEY` | AI | sì | `free_ai_router.py:57` |
| `META_MUSE_API_KEY` | AI | sì | `free_ai_router.py:56` |
| `META_MUSE_BASE_URL` | AI | no | `free_ai_router.py:78` |
| `META_MUSE_ENABLED` | AI | no | `free_ai_router.py:63` |
| `META_MUSE_IMAGE_ENABLED` | AI | no | `free_ai_router.py:73` |
| `META_MUSE_IMAGE_MODEL` | AI | no | `free_ai_router.py:86` |
| `META_MUSE_IMAGE_TIMEOUT_SEC` | AI | no | `free_ai_router.py:1904` |
| `META_MUSE_MODEL` | AI | no | `free_ai_router.py:82` |
| `META_MUSE_REASONING_EFFORT` | AI | no | `free_ai_router.py:90` |
| `META_MUSE_TIMEOUT_SEC` | AI | no | `free_ai_router.py:1880` |
| `MODEL_API_KEY` | AI | sì | `free_ai_router.py:58` |
| `MUSIC_MODEL_OVERRIDE` | AI | no | `main.py:60` |
| `OPENCODE_ALLOW_CHEAP_PAID` | AI | no | `free_ai_router.py:2121` |
| `OPENCODE_ALLOW_GEMINI_FALLBACK_IN_TEST` | AI | no | `opencode_reviewer.py:1076` |
| `OPENCODE_ALLOW_PAID_FALLBACK_IN_TEST` | AI | no | `opencode_reviewer.py:1010` |
| `OPENCODE_API_KEY` | AI | sì | `free_ai_router.py:892` |
| `OPENCODE_AUTO_APPLY` | AI | no | `.github/workflows/opencode_review.yml:135` |
| `OPENCODE_CHAIN_BUDGET_SEC` | AI | no | `opencode_reviewer.py:87` |
| `OPENCODE_CHEAP_MODEL` | AI | no | `free_ai_router.py:970` |
| `OPENCODE_FREE_MODEL` | AI | no | `free_ai_router.py:857` |
| `OPENCODE_GEMINI_FALLBACK_MODEL` | AI | no | `opencode_reviewer.py:842` |
| `OPENCODE_GO_MODEL` | AI | no | `free_ai_router.py:940` |
| `OPENCODE_LLM_ROUTER` | AI | no | `review/scoring.py:125` |
| `OPENCODE_MAX_MODELS` | AI | no | `opencode_reviewer.py:88` |
| `OPENCODE_MODEL` | AI | no | `opencode_reviewer.py:628` |
| `OPENCODE_SESSION_ID` | AI | no | `free_ai_router.py:188` |
| `OPENCODE_TIMEOUT_SEC` | AI | no | `opencode_reviewer.py:86` |
| `OPENCODE_USER_AGENT` | AI | no | `free_ai_router.py:1369` |
| `OPENCODE_USE_GO` | AI | no | `free_ai_router.py:2085` |
| `OPENCODE_ZEN_ALLOW_PUBLIC` | AI | no | `free_ai_router.py:2045` |
| `OPENROUTER_API_KEY` | AI | sì | `free_ai_router.py:1938` |
| `OPENROUTER_FREE_IMAGE_MODEL` | AI | no | `free_ai_router.py:799` |
| `OPENROUTER_FREE_MODEL` | AI | no | `free_ai_router.py:760` |
| `OPENROUTER_FREE_MUSIC_MODEL` | AI | no | `free_ai_router.py:801` |
| `PROMPT_ADAPTATION_ENABLED` | AI | no | `prompt_adapter.py:18` |
| `SYSTEM_PROMPTS_FILE` | AI | no | `prompt_registry.py:35` |
| `USER_PROMPTS_FILE` | AI | no | `prompt_registry.py:196` |
| `USER_PROMPT_INPUT` | AI | no | `main.py:62` |
| `BUFFER_ALLOW_TEST_HTTP` | Buffer | no | `notify_buffer.py:412` |
| `BUFFER_API_TOKEN` | Buffer | sì | `buffer_spotify_relaunch.py:341` |
| `BUFFER_API_TOKEN_CHANNEL_B` | Buffer | sì | `channels.py:129` |
| `BUFFER_IG_ATTACH_AUDIO` | Buffer | no | `notify_buffer.py:442` |
| `BUFFER_MODE` | Buffer | no | `notify_buffer.py:20` |
| `BUFFER_RELAUNCH_MODE` | Buffer | no | `buffer_spotify_relaunch.py:15` |
| `RCLONE_CONF` | Drive | sì | `.github/workflows/apply_drive_social.yml:55` |
| `ACCOUNT_ALIAS` | Generale | no | `mark_gmail_read.py:60` |
| `ALLOWED_USER_ID` | Generale | no | `vercel_bot/api/internal_api.py:1848` |
| `ALLOW_INSECURE_TELEGRAM_WEBHOOK` | Generale | no | `vercel_bot/api/webhook.py:162` |
| `ALLOW_INSECURE_WEBHOOK` | Generale | no | `vercel_bot/api/webhook.py:163` |
| `ANALYTICS_DATA_DIR` | Generale | no | `analytics/dashboard.py:27` |
| `APPLY_MODE` | Generale | no | `drive_social_apply.py:487` |
| `ARTIST_NAME` | Generale | no | `main.py:65` |
| `AUDIT_BUDGET_SECONDS` | Generale | no | `yt_catalog_audit.py:99` |
| `AUDIT_COMPACT_DAYS` | Generale | no | `yt_catalog_audit.py:104` |
| `AUDIT_COOLDOWN_DAYS` | Generale | no | `yt_catalog_audit.py:101` |
| `AUDIT_EVAL_DAYS` | Generale | no | `yt_catalog_audit.py:102` |
| `AUDIT_MAX_PROPOSALS` | Generale | no | `yt_catalog_audit.py:100` |
| `AUDIT_MODIFIED_COOLDOWN_DAYS` | Generale | no | `audit_cooldown.py:29` |
| `AUDIT_PENDING_EXPIRE_DAYS` | Generale | no | `yt_catalog_audit.py:103` |
| `AUDIT_PROPOSAL_COOLDOWN_DAYS` | Generale | no | `youtube/audit_scoring.py:14` |
| `AUTHOR_NAME` | Generale | no | `channels.py:138` |
| `AUTO_APPLY_RECOMMENDED` | Generale | no | `opencode_reviewer.py:81` |
| `AUTO_MERGE_AFTER_RESOLVE` | Generale | no | `pr_conflict_resolver.py:31` |
| `AUTO_MERGE_PR` | Generale | no | `opencode_reviewer.py:80` |
| `AUTO_POST_COMMENT` | Generale | no | `yt_catalog_apply.py:33` |
| `BOT_REPO` | Generale | no | `vercel_bot/api/webhook_constants.py:25` |
| `BOT_USAGE_TRACKING` | Generale | no | `vercel_bot/api/command_usage.py:96` |
| `CF_ACCOUNT_ID` | Generale | no | `free_ai_router.py:110` |
| `CF_API_TOKEN` | Generale | sì | `free_ai_router.py:103` |
| `CHANNELS_CONFIG` | Generale | no | `channels.py:36` |
| `CHANNEL_AUDIT_COOLDOWN_DAYS` | Generale | no | `yt_catalog_audit.py:1268` |
| `CHANNEL_A_SECRET_SUFFIX` | Generale | sì | `.github/workflows/apply_drive_social.yml:61` |
| `CHANNEL_B_SECRET_SUFFIX` | Generale | sì | `.github/workflows/apply_drive_social.yml:58` |
| `CHANNEL_SEO_THRESHOLD` | Generale | no | `yt_catalog_audit.py:1269` |
| `CLOUDFLARE_ACCOUNT_ID` | Generale | no | `free_ai_router.py:109` |
| `CLOUDFLARE_API_KEY` | Generale | sì | `free_ai_router.py:102` |
| `CLOUDFLARE_API_TOKEN` | Generale | sì | `free_ai_router.py:101` |
| `CLOUDFLARE_IMAGE_ENABLED` | Generale | no | `free_ai_router.py:151` |
| `CLOUDFLARE_IMAGE_STEPS` | Generale | no | `free_ai_router.py:1742` |
| `CLOUDFLARE_IMAGE_TIMEOUT_SEC` | Generale | no | `free_ai_router.py:1826` |
| `CUSTOM_INSTRUCTION` | Generale | no | `opencode_reviewer.py:53` |
| `DEFAULT_ARTIST_NAME` | Generale | no | `.github/workflows/run_agent.yml:78` |
| `DEFAULT_CHANNEL` | Generale | no | `channels.py:72` |
| `DRIVE_AUDIT_MAX_PROPOSALS` | Generale | no | `drive_social_audit.py:457` |
| `DRIVE_SOCIAL_ROOTS` | Generale | no | `buffer_spotify_relaunch.py:203` |
| `DRIVE_URL` | Generale | no | `notify_grok.py:91` |
| `ENABLE_AUTOMATION_WORKFLOWS` | Generale | no | `.github/workflows/apply_drive_social.yml:33` |
| `ENABLE_BONUS_VARIANTS` | Generale | no | `audio_video_variants.py:18` |
| `ENABLE_SHORTS_RETENTION_FX` | Generale | no | `shorts_retention_engine.py:16` |
| `EVOLVE_FORCE` | Generale | no | `prompt_evolution.py:515` |
| `EXPRESS_30D_MAX_H` | Generale | no | `yt_launch_express_check.py:52` |
| `EXPRESS_30D_MIN_H` | Generale | no | `yt_launch_express_check.py:51` |
| `EXPRESS_30D_UNDER_RATIO` | Generale | no | `yt_launch_express_check.py:53` |
| `EXPRESS_48H_MAX_H` | Generale | no | `yt_launch_express_check.py:26` |
| `EXPRESS_48H_MIN_H` | Generale | no | `yt_launch_express_check.py:25` |
| `EXPRESS_48H_UNDER_RATIO` | Generale | no | `yt_launch_express_check.py:27` |
| `EXPRESS_7D_MAX_H` | Generale | no | `yt_launch_express_check.py:39` |
| `EXPRESS_7D_MIN_H` | Generale | no | `yt_launch_express_check.py:38` |
| `EXPRESS_7D_UNDER_RATIO` | Generale | no | `yt_launch_express_check.py:40` |
| `FFMPEG_TIMEOUT_SEC` | Generale | no | `main.py:76` |
| `FOLDER_NAME` | Generale | no | `notify_buffer.py:21` |
| `FORCE_OPTIMIZE` | Generale | no | `optimize_gmail_prompts.py:21` |
| `FORCE_RESCHEDULE` | Generale | no | `smart_release_launcher.py:24` |
| `FORCE_SCHEDULE` | Generale | no | `yt_schedule_audit.py:388` |
| `FREE_CASCADE_BUDGET_SEC` | Generale | no | `free_ai_router.py:1978` |
| `FREE_CASCADE_MAX_ATTEMPTS` | Generale | no | `free_ai_router.py:1979` |
| `FREE_CASCADE_MAX_PER_TIER` | Generale | no | `free_ai_router.py:1980` |
| `GROK_TRANSLATION_WEBHOOK_URL` | Generale | sì | `vercel_bot/api/webhook_constants.py:10` |
| `GROK_WEBHOOK_KEY` | Generale | sì | `notify_grok.py:89` |
| `GROK_WEBHOOK_TOKEN` | Generale | sì | `notify_grok.py:89` |
| `GROK_WEBHOOK_URL` | Generale | sì | `notify_grok.py:84` |
| `IDEA_ID` | Generale | no | `main.py:66` |
| `IDEMPOTENCY_ALLOW_LOCAL` | Generale | no | `vercel_bot/api/internal_api.py:152` |
| `INTERNAL_API_SECRET` | Generale | sì | `vercel_bot/api/internal_api.py:1848` |
| `ITEM_ID` | Generale | no | `scheduled_posts_apply.py:155` |
| `KEEP_LATEST_PROD` | Generale | no | `scripts/cleanup_vercel_deployments.py:268` |
| `MAIL_ID` | Generale | no | `send_curator_email.py:20` |
| `MARKET` | Generale | no | `main.py:64` |
| `MAX_AUTO_APPLY_PROPOSALS` | Generale | no | `opencode_reviewer.py:83` |
| `MAX_COMMENT_REPLIES_PER_RUN` | Generale | no | `comments_monitor.py:34` |
| `MAX_CONFLICT_PRS_PER_RUN` | Generale | no | `pr_conflict_resolver.py:32` |
| `MAX_DELETES_PER_RUN` | Generale | no | `scripts/cleanup_vercel_deployments.py:270` |
| `MAX_EXPRESS_PROPOSALS_PER_RUN` | Generale | no | `yt_launch_express_check.py:17` |
| `MAX_PROPOSALS_PER_CHANNEL` | Generale | no | `yt_catalog_audit.py:98` |
| `MAX_SOCIAL_PROPOSALS_PER_CHANNEL` | Generale | no | `social_audit.py:35` |
| `MAX_TOTAL_PROPOSALS` | Generale | no | `yt_catalog_audit.py:97` |
| `MAX_WATCH_PRS_PER_RUN` | Generale | no | `pr_merge_watcher.py:19` |
| `MESSAGE_ID` | Generale | no | `mark_gmail_read.py:61` |
| `MIN_AGE_DAYS` | Generale | no | `scripts/cleanup_vercel_deployments.py:267` |
| `NOTIFY_IF_EMPTY` | Generale | no | `comments_monitor.py:35` |
| `OAUTHLIB_RELAX_TOKEN_SCOPE` | Generale | sì | `vercel_bot/api/webhook_youtube_auth.py:844` |
| `PII_DENYLIST` | Generale | sì | `scripts/pii_gate.py:33` |
| `PROPOSAL_ID` | Generale | no | `opencode_reviewer.py:51` |
| `PUBLIC_BASE_URL` | Generale | no | `vercel_bot/api/internal_api.py:1443` |
| `REPLY_ID` | Generale | no | `send_comment_reply.py:16` |
| `RETRY_PLATFORMS` | Generale | no | `social_apply.py:16` |
| `REVIEW_MODE` | Generale | no | `opencode_reviewer.py:47` |
| `SCHEDULE_MARKET` | Generale | no | `scheduled_posts_audit.py:37` |
| `SCHEDULE_MIN_GAP_HOURS` | Generale | no | `scheduled_posts_audit.py:38` |
| `SELECTED_OPTION` | Generale | no | `opencode_reviewer.py:52` |
| `SEND_REPLY_CLAIM_TTL_SECONDS` | Generale | no | `send_comment_reply.py:20` |
| `SMART_LINK_BASE_URL` | Generale | no | `buffer_spotify_relaunch.py:77` |
| `SOCIAL_COMPACT_DAYS` | Generale | no | `social_audit.py:37` |
| `SOCIAL_PENDING_EXPIRE_DAYS` | Generale | no | `social_audit.py:36` |
| `SONG_NAME` | Generale | no | `notify_buffer.py:23` |
| `SONG_SUMMARY_INPUT` | Generale | no | `translate_song_autonomous.py:568` |
| `SONG_TITLE_INPUT` | Generale | no | `translate_song_autonomous.py:559` |
| `TARGET_ID` | Generale | no | `drive_social_apply.py:486` |
| `TIMEZONE` | Generale | no | `gmail_digest.py:723` |
| `TREND_CACHE_FILE` | Generale | no | `trend_sources.py:529` |
| `TREND_CACHE_TTL_HOURS` | Generale | no | `trend_sources.py:524` |
| `TREND_SOURCES_ALLOW_HTTP` | Generale | no | `trend_sources.py:510` |
| `TREND_WINDOW_DAYS` | Generale | no | `generate_ideas.py:107` |
| `UNSUB_ID` | Generale | no | `unsubscribe_service.py:20` |
| `UPLOAD_OUTPUT_ARTIFACTS` | Generale | no | `.github/workflows/run_agent.yml:201` |
| `USD_TO_EUR_RATE` | Generale | no | `usage_tracker.py:118` |
| `USER_GENRE_INPUT` | Generale | no | `main.py:63` |
| `GH_TOKEN` | GitHub | sì | `pr_merge_watcher.py:310` |
| `GITHUB_REPOSITORY` | GitHub | no | `buffer_spotify_relaunch.py:61` |
| `GITHUB_RUN_ID` | GitHub | no | `send_comment_reply.py:62` |
| `GITHUB_SECRETS_TOKEN` | GitHub | sì | `vercel_bot/api/webhook_youtube_auth.py:381` |
| `GITHUB_TOKEN` | GitHub | sì | `pr_merge_watcher.py:310` |
| `PR_BASE_REF` | GitHub | no | `opencode_reviewer.py:50` |
| `PR_BOT_TOKEN` | GitHub | sì | `.github/workflows/apply_drive_social.yml:75` |
| `PR_HEAD_REF` | GitHub | no | `opencode_reviewer.py:49` |
| `PR_MERGE_ALLOWED_AUTHORS` | GitHub | no | `opencode_reviewer.py:1276` |
| `PR_MERGE_ALLOWED_LABELS` | GitHub | no | `opencode_reviewer.py:1279` |
| `PR_NUMBER` | GitHub | no | `opencode_reviewer.py:48` |
| `GMAIL_ACCOUNTS` | Gmail | sì | `.github/workflows/check_oauth_tokens.yml:49` |
| `GMAIL_AUTO_READ_DAYS` | Gmail | no | `gmail_digest.py:149` |
| `GMAIL_CLIENT_ID` | Gmail | no | `gmail_digest.py:50` |
| `GMAIL_CLIENT_SECRET` | Gmail | sì | `gmail_digest.py:51` |
| `GMAIL_DIGEST_STATE_SEED` | Gmail | no | `.github/workflows/gmail_digest_cron.yml:68` |
| `GMAIL_ENFORCE_IDENTITY` | Gmail | no | `vercel_bot/api/webhook_youtube_auth.py:179` |
| `GMAIL_HTTP_TIMEOUT_SEC` | Gmail | no | `gmail_digest.py:562` |
| `GMAIL_LEGACY_SECRET_1` | Gmail | sì | `.github/workflows/check_oauth_tokens.yml:51` |
| `GMAIL_LEGACY_SECRET_2` | Gmail | sì | `.github/workflows/check_oauth_tokens.yml:52` |
| `GMAIL_LEGACY_SECRET_3` | Gmail | sì | `.github/workflows/check_oauth_tokens.yml:53` |
| `GMAIL_LEGACY_SECRET_4` | Gmail | sì | `.github/workflows/check_oauth_tokens.yml:54` |
| `GMAIL_REFRESH_ACCOUNT1` | Gmail | sì | `.github/workflows/check_oauth_tokens.yml:51` |
| `GMAIL_REFRESH_ACCOUNT2` | Gmail | sì | `.github/workflows/check_oauth_tokens.yml:52` |
| `GMAIL_REFRESH_ACCOUNT3` | Gmail | sì | `.github/workflows/check_oauth_tokens.yml:53` |
| `GMAIL_REFRESH_ACCOUNT4` | Gmail | sì | `.github/workflows/check_oauth_tokens.yml:54` |
| `GMAIL_TOKEN_ENV_ALIASES` | Gmail | sì | `.github/workflows/ai_smoke_test.yml:17` |
| `STATE_DIR` | Stato | no | `scripts/state_repo.py:39` |
| `STATE_ENCRYPTION_KEY` | Stato | sì | `.github/workflows/gmail_digest_cron.yml:66` |
| `STATE_REPO` | Stato | no | `scripts/state_repo.py:147` |
| `STATE_REPO_TOKEN` | Stato | sì | `scripts/state_repo.py:44` |
| `TELEGRAM_CHAT_ID` | Telegram | no | `comments_monitor.py:28` |
| `TELEGRAM_TOKEN` | Telegram | sì | `comments_monitor.py:27` |
| `TELEGRAM_WEBHOOK_SECRET` | Telegram | sì | `vercel_bot/api/internal_api.py:1848` |
| `KV_REST_API_TOKEN` | Vercel/Web | sì | `vercel_bot/api/kv_store.py:24` |
| `KV_REST_API_URL` | Vercel/Web | no | `vercel_bot/api/kv_store.py:19` |
| `UPSTASH_REDIS_REST_TOKEN` | Vercel/Web | sì | `vercel_bot/api/kv_store.py:23` |
| `UPSTASH_REDIS_REST_URL` | Vercel/Web | no | `vercel_bot/api/kv_store.py:18` |
| `VERCEL_DEPLOY_HOOK_URL` | Vercel/Web | no | `vercel_bot/api/webhook_youtube_auth.py:425` |
| `VERCEL_ENV` | Vercel/Web | no | `vercel_bot/api/webhook.py:158` |
| `VERCEL_GIT_REPO_OWNER` | Vercel/Web | no | `vercel_bot/api/webhook_constants.py:27` |
| `VERCEL_GIT_REPO_SLUG` | Vercel/Web | no | `vercel_bot/api/webhook_constants.py:28` |
| `VERCEL_PROJECT_ID` | Vercel/Web | no | `scripts/cleanup_vercel_deployments.py:261` |
| `VERCEL_PROJECT_IDS` | Vercel/Web | no | `scripts/cleanup_vercel_deployments.py:260` |
| `VERCEL_TEAM_ID` | Vercel/Web | no | `scripts/cleanup_vercel_deployments.py:257` |
| `VERCEL_TOKEN` | Vercel/Web | sì | `scripts/cleanup_vercel_deployments.py:253` |
| `YT_AUDIT_CATALOG_CACHE_TTL_S` | YouTube | no | `yt_catalog_audit.py:1640` |
| `YT_AUDIT_MAX_PROPOSALS` | YouTube | no | `yt_catalog_audit.py:2118` |
| `YT_AUDIT_MODE` | YouTube | no | `yt_catalog_audit.py:1991` |
| `YT_AUDIT_PER_VIDEO_TIMEOUT_S` | YouTube | no | `yt_catalog_audit.py:1988` |
| `YT_AUDIT_PUSH_EACH_PROPOSAL` | YouTube | no | `yt_catalog_audit.py:1935` |
| `YT_AUDIT_RETRY_BASE_DELAY_S` | YouTube | no | `yt_catalog_audit.py:2132` |
| `YT_AUDIT_TIME_BUDGET_S` | YouTube | no | `yt_catalog_audit.py:2117` |
| `YT_AUDIT_WORKERS` | YouTube | no | `yt_catalog_audit.py:2130` |
| `YT_CHANNEL_ID_CHANNEL_A` | YouTube | no | `vercel_bot/api/webhook_youtube_auth.py` |
| `YT_CHANNEL_ID_CHANNEL_B` | YouTube | no | `vercel_bot/api/webhook_youtube_auth.py` |
| `YT_CLIENT_ID` | YouTube | no | `drive_social_audit.py:326` |
| `YT_CLIENT_SECRET` | YouTube | sì | `drive_social_audit.py:326` |
| `YT_CONTENT_OWNER_ID` | YouTube | no | `yt_monetization.py:28` |
| `YT_DAILY_QUOTA_BUDGET` | YouTube | no | `core_utils.py:232` |
| `YT_MONETIZATION_POLICY_ID` | YouTube | no | `yt_monetization.py:32` |
| `YT_OAUTH_BASE_URL` | YouTube | no | `vercel_bot/api/webhook_youtube_auth.py:546` |
| `YT_OAUTH_CLIENT_JSON` | YouTube | no | `vercel_bot/api/webhook_youtube_auth.py:241` |
| `YT_OAUTH_REDIRECT_URI` | YouTube | no | `vercel_bot/api/webhook_youtube_auth.py:211` |
| `YT_OAUTH_STATE_SECRET` | YouTube | sì | `vercel_bot/api/internal_api.py:1848` |
| `YT_REFRESH_TOKEN_CHANNEL_A` | YouTube | sì | `.github/workflows/apply_drive_social.yml:61` |
| `YT_REFRESH_TOKEN_CHANNEL_B` | YouTube | sì | `.github/workflows/apply_drive_social.yml:62` |
| `YT_SCHEDULE_MIN_GAP_HOURS` | YouTube | no | `scheduled_posts_audit.py:39` |

- I valori di esempio in `.env.example` sono placeholder: non contengono dati reali.
