"""Costruzione dei prompt operativi per la review OpenCode."""

import json

from review.parsing import DEFAULT_REPORT_FILE


def build_report_schema_instructions(report_file: str = DEFAULT_REPORT_FILE) -> str:
    """Restituisce il blocco di istruzioni sul formato del report JSON."""
    return f"""
AL TERMINE DEL LAVORO, SCRIVI OBBLIGATORIAMENTE IL FILE `{report_file}` CON QUESTO SCHEMA JSON ESATTO (valido UTF-8, zero markdown):
{{
  "summary_it": "Riassunto chiaro e sintetico in italiano (max 450 caratteri) della review eseguita.",
  "applied_fixes": ["Elenco concreto di bug fix, ottimizzazioni o semplificazioni strutturali applicati"],
  "structure_findings": ["Valutazioni concrete sulla struttura dei file: file da eliminare, accorpare o riorganizzare per semplificare il repo"],
  "tests_reviewed": "Sintesi in italiano di come hai verificato/migliorato i test unitari",
  "decision_proposals": [
    {{
      "title": "Titolo breve della miglioria o riorganizzazione file (max 80 caratteri)",
      "context": "Spiegazione sintetica in italiano del problema/opportunità e file coinvolti (max 260 caratteri)",
      "options": [
        {{"key": "A", "label": "Nome breve opzione A (max 36 char)", "description": "Cosa fa e pro/contro (max 180 char)"}},
        {{"key": "B", "label": "Nome breve opzione B (max 36 char)", "description": "Cosa fa e pro/contro (max 180 char)"}}
      ],
      "recommended": "A"
    }}
  ]
}}

VINCOLI CRITICI:
- NON eseguire mai `git commit`, `git push`, `gh pr` o comandi distruttivi (ci pensa l'orchestratore).
- NON toccare né eliminare mai i file di stato runtime JSON (history.json, seen_comments.json, pending_comment_replies.json, yt_audit_proposals.json, pending_emails.json, ai_usage_log.json, opencode_review_state.json, opencode_review_proposals.json, prompts.json).
- NON eliminare né rinominare entrypoint richiamati da `.github/workflows/*.yml` o `vercel_bot/api/` senza aggiornare tutti i riferimenti (per riorganizzazioni grandi usa `decision_proposals`).
- Esegui `TESTING=1 OPENCODE_LLM_ROUTER=0 python3 -m unittest discover -s tests` prima di concludere e assicurati che TUTTI i test passino al 100%.
- Applica direttamente SOLO bug fix sicuri, rimozioni di file realmente morti/inutilizzati (0 riferimenti), accorpamenti di micro-helper ridondanti (aggiornando import e test) e miglioramenti ai test.
- MODALITÀ AUTONOMA ATTIVA (non attendere OK manuale): applica DIRETTAMENTE le migliorie e l'opzione consigliata (con relativi test unitari verdi). Se inserisci comunque voci in `decision_proposals`, imposta sempre `recommended` sull'opzione migliore: l'orchestratore la applicherà automaticamente sul branch della PR senza attendere conferme.
"""


def uses_repo_context(
    effective_mode: str,
    *,
    proposal: dict | None = None,
    custom_instruction: str = "",
) -> bool:
    """Indica se il prompt richiede inventario e diagnostica del repository."""
    if effective_mode == "pr":
        return False
    if effective_mode == "apply" and proposal:
        return False
    if effective_mode == "custom" and custom_instruction:
        return False
    return True


def build_review_prompt(
    effective_mode: str,
    *,
    commits_context: str = "",
    pr_context: str = "",
    proposal: dict | None = None,
    selected_option: str = "",
    custom_instruction: str = "",
    report_file: str = DEFAULT_REPORT_FILE,
    repo_inventory: str = "",
    structure_diag: str = "",
) -> str:
    """Costruisce il prompt operativo per OpenCode con verifica codice + struttura file e report JSON strutturato."""
    report_schema_instructions = build_report_schema_instructions(report_file)

    if effective_mode == "pr":
        return (
            "Sei un Senior Staff Python & AI Code Reviewer. Esegui la CODE REVIEW rigorosa della seguente Pull Request "
            "del repository `MusicCreation`.\n\n"
            f"{pr_context}\n\n"
            "Obiettivi:\n"
            "1. Esamina i file e le modifiche introdotte dalla Pull Request (leggendo il contesto necessario nei file toccati).\n"
            "2. Verifica anche la STRUTTURA DEI FILE toccati dalla PR: segnala o semplifica subito eventuali micro-file superflui che andrebbero accorpati in moduli esistenti, duplicazioni o file residui non necessari.\n"
            "3. Se rilevi bug, edge-case, regressioni, codice incompleto o test mancanti, APPLICA DIRETTAMENTE le correzioni/semplificazioni ai file della PR.\n"
            "4. Se la PR è già pulita, semplice e solida, non forzare modifiche inutili: conferma l'esito positivo nel report.\n"
            "5. Esegui `TESTING=1 OPENCODE_LLM_ROUTER=0 python3 -m unittest discover -s tests` e assicurati che tutta la suite sia verde al 100% prima del merge.\n"
            + report_schema_instructions
        )

    if effective_mode == "apply" and proposal:
        if custom_instruction:
            chosen_block = f"ISTRUZIONE PERSONALIZZATA DELL'UTENTE (priorità assoluta):\n{custom_instruction}\n"
        else:
            opt_key = selected_option.strip().upper()
            matched_opt = next(
                (o for o in (proposal.get("options") or []) if str(o.get("key", "")).upper() == opt_key),
                None,
            )
            chosen_block = (
                f"OPZIONE SCELTA DALL'UTENTE: {opt_key}\n"
                f"Dettaglio opzione: {json.dumps(matched_opt, ensure_ascii=False) if matched_opt else opt_key}\n"
            )
        return (
            "Sei un Senior Staff Python & AI Engineer incaricato di applicare la decisione scelta dall'utente sul repository MusicCreation "
            "(le modifiche verranno aperte in una Pull Request dedicata e poi revisionate prima del merge su main).\n\n"
            f"PROPOSTA ORIGINALE:\n"
            f"- Titolo: {proposal.get('title', '')}\n"
            f"- Contesto: {proposal.get('context', '')}\n\n"
            f"{chosen_block}\n"
            "Compiti:\n"
            "1. Implementa in modo pulito, sicuro e completo la scelta/istruzione richiesta (aggiornando import, test e workflow se coinvolti).\n"
            "2. Aggiungi o aggiorna i relativi unit test in `tests/`.\n"
            "3. Esegui `TESTING=1 OPENCODE_LLM_ROUTER=0 python3 -m unittest discover -s tests` verificando che tutta la suite passi.\n"
            + report_schema_instructions
        )

    if effective_mode == "custom" and custom_instruction:
        return (
            "Sei un Senior Staff Python & AI Engineer incaricato di eseguire la seguente istruzione personalizzata sul repository MusicCreation "
            "(le modifiche verranno aperte in una Pull Request dedicata, revisionate e poi mergiate su main).\n\n"
            f"ISTRUZIONE UTENTE:\n{custom_instruction}\n\n"
            "Compiti:\n"
            "1. Analizza i file rilevanti del repository.\n"
            "2. Applica le modifiche richieste con codice pulito, struttura semplice e test unitari aggiornati.\n"
            "3. Se trovi alternative architetturali/strutturali rilevanti su cui chiedere conferma, inseriscile in `decision_proposals`.\n"
            "4. Esegui `TESTING=1 OPENCODE_LLM_ROUTER=0 python3 -m unittest discover -s tests`.\n"
            + report_schema_instructions
        )

    extra_ctx = f"\n\n{commits_context}\n" if commits_context else ""
    return (
        "Sei un Senior Staff Python & Software Architect Code Reviewer. Esegui una CODE REVIEW ANALITICA E STRUTTURALE "
        "del repository `MusicCreation`.\n"
        "Le modifiche verranno aperte su un branch dedicato con Pull Request, revisionate e poi mergiate su `main`.\n\n"
        f"{structure_diag}\n\n"
        "MAPPA FILE PYTHON PRINCIPALI:\n"
        f"{repo_inventory}{extra_ctx}\n\n"
        "Obiettivi (rispetta il budget di tempo ~2-3 minuti):\n"
        "1. VERIFICA DETTAGLIATA STRUTTURA FILE: usa la diagnostica sopra per valutare se la struttura del repository può essere semplificata:\n"
        "   - Elimina direttamente solo file davvero orfani/morti/temporanei verificati con 0 riferimenti in codice, test, workflow e Vercel.\n"
        "   - Accorpa direttamente piccoli helper duplicati o micro-moduli inutilmente frammentati se sicuro e non-breaking, aggiornando tutti gli import e i test.\n"
        "   - Per ristrutturazioni più ampie (es. creare sottopackage, spostare molti file root, unificare moduli di dominio o cambiare entrypoint di workflow), NON forzare spostamenti rischiosi: descrivi il piano con opzioni A/B/C in `decision_proposals` e riassumi le osservazioni in `structure_findings`.\n"
        "2. QUALITÀ CODICE & BUG FIX: NON leggere file JSON di dati/log o cartelle output/previews; ispeziona i 5-7 moduli Python più critici e applica 2-4 bug fix reali o ottimizzazioni sicure.\n"
        "3. TEST UNITARI: aggiorna o aggiungi i test per i fix e le semplificazioni applicate, poi esegui `TESTING=1 OPENCODE_LLM_ROUTER=0 python3 -m unittest discover -s tests`.\n"
        f"4. Scrivi subito `{report_file}` (compilando anche `structure_findings`) non appena i test sono verdi.\n"
        + report_schema_instructions
    )
