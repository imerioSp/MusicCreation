# AGENTS

- Parla in italiano, tono diretto.
- Prima di modificare: leggi il file/diff indicato; non toccare altro.
- YouTube scheduling: usa `smart_scheduler.YT_MIN_GAP_HOURS=6` e `YT_MAX_PER_DAY=3` (costanti condivise). Nessun valore hardcoded diverso.
- Auto-merge PR: solo `pr_merge_watcher.yml` può fare merge, e solo per autori o etichette in allowlist. Gli altri workflow preparano/applicano proposte.
- Niente push diretto per stati JSON: usa `scripts/git_safe_push.sh` / flusso merge_state_json.
- Niente azioni reali su YouTube/Gmail/Telegram/Buffer/DistroKid nei test: solo mock/unit/CI.
- Errori/notifiche utente: messaggio chiaro (cosa è successo + cosa fare), no stack trace grezzo.
- Distinguere sempre "proposto" vs "applicato" nei report.
