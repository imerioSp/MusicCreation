"""
Validatore automatico a 0 token AI delle regole definite in `RULES.md`.
Eseguibile sia da CLI (`python3 rules_validator.py`) sia dentro `tests/test_code_rules.py`.
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

REQUIRED_RULE_SECTIONS = (
    "## 1. AI Routing",
    "## 2. Gestione Centralizzata",
    "## 3. Resilienza",
    "## 4. Sicurezza",
    "## 5. Pubblicazione",
    "## 6. Audio",
    "## 7. Test Automatici",
    "## 8. GitHub Actions",
)

REQUIRED_PROMPT_IDS = (
    "main.songwriting",
    "main.cover_art",
    "generate_ideas.daily_trends",
    "gmail_digest.triage",
    "gmail_digest.pdf_billing",
    "gmail_digest.billing_compare",
    "gmail_digest.curators",
    "curator_crm.reply_analysis",
    "curator_crm.followup",
    "comments_monitor.smm_reply",
    "social_audit.analyze",
    "yt_catalog_audit.optimize",
)


def validate_repository(repo_root: str | Path = ".") -> list[str]:
    root = Path(repo_root)
    violations: list[str] = []

    # 1) Verifica RULES.md
    rules_file = root / "RULES.md"
    if not rules_file.is_file():
        violations.append("RULES.md mancante nella root del repository.")
    else:
        r_txt = rules_file.read_text(encoding="utf-8")
        for sec in REQUIRED_RULE_SECTIONS:
            if sec not in r_txt:
                violations.append(f"RULES.md incompleto: sezione mancante '{sec}'.")

    # 2) Verifica system_prompts.json
    sp_file = root / "system_prompts.json"
    if not sp_file.is_file():
        violations.append("system_prompts.json mancante nella root del repository.")
    else:
        try:
            sp_data = json.loads(sp_file.read_text(encoding="utf-8"))
        except Exception as exc:
            violations.append(f"system_prompts.json non valido: {exc}")
            sp_data = {}
        if isinstance(sp_data, dict):
            if int(sp_data.get("version") or 0) < 1:
                violations.append("system_prompts.json deve dichiarare 'version' >= 1.")
            if not sp_data.get("global_rules"):
                violations.append("system_prompts.json deve contenere 'global_rules' non vuoto.")
            prompts = sp_data.get("prompts") or {}
            for pid in REQUIRED_PROMPT_IDS:
                entry = prompts.get(pid)
                if not isinstance(entry, dict) or not str(entry.get("system_template") or "").strip():
                    violations.append(f"system_prompts.json: prompt obbligatorio mancante o vuoto '{pid}'.")

    # 3) Verifica sintassi Python di tutti i moduli root
    for py_file in sorted(root.glob("*.py")):
        try:
            ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        except SyntaxError as exc:
            violations.append(f"Errore di sintassi in {py_file.name}: {exc}")

    # 4) Verifica workflow GitHub Actions (nessun actions/checkout@v4 deprecato)
    wf_dir = root / ".github" / "workflows"
    if wf_dir.is_dir():
        for wf in sorted(wf_dir.glob("*.yml")):
            w_txt = wf.read_text(encoding="utf-8")
            if "actions/checkout@v4" in w_txt:
                violations.append(f"Workflow {wf.name} usa ancora actions/checkout@v4 (aggiornare a @v5).")

    # 5) Verifica anti-regressione doppio record_response in gmail_digest.py
    gd_file = root / "gmail_digest.py"
    if gd_file.is_file():
        gd_txt = gd_file.read_text(encoding="utf-8")
        if re.search(r"_USAGE\.record_response\([^\n]+\)\s*\n\s*_USAGE\.record_response\(", gd_txt):
            violations.append("gmail_digest.py contiene doppio _USAGE.record_response consecutivo.")

    # 6) Verifica anti-regressione locals().get("due_utc") in buffer_spotify_relaunch.py
    bsr_file = root / "buffer_spotify_relaunch.py"
    if bsr_file.is_file():
        bsr_txt = bsr_file.read_text(encoding="utf-8")
        if 'locals().get("due_utc"' in bsr_txt:
            violations.append("buffer_spotify_relaunch.py usa ancora locals().get('due_utc') non sicuro.")

    # 7) Verifica provider_name OpenCode Go in translate_song_autonomous.py
    tsa_file = root / "translate_song_autonomous.py"
    if tsa_file.is_file():
        tsa_txt = tsa_file.read_text(encoding="utf-8")
        if 'provider_name="opencode_free"' in tsa_txt and "OPENCODE_GO_BASE_URL" in tsa_txt:
            violations.append("translate_song_autonomous.py passa provider_name='opencode_free' a OPENCODE_GO_BASE_URL.")

    # 8) Verifica nessun TEXT_MODEL hardcoded nei moduli migrati
    for mod_name in ("main.py", "gmail_digest.py", "comments_monitor.py", "social_audit.py", "yt_catalog_audit.py", "yt_playlist_audit.py"):
        mf = root / mod_name
        if mf.is_file():
            mtxt = mf.read_text(encoding="utf-8")
            if re.search(r'^(?:TEXT_)?MODEL\s*=\s*["\']gemini-3\.8-flash["\']', mtxt, re.MULTILINE):
                violations.append(f"{mod_name} hardcoda gemini-3.8-flash invece di usare ai_config.TEXT_MODEL.")

    return violations


if __name__ == "__main__":
    errs = validate_repository(".")
    if errs:
        print("❌ Violazioni RULES.md rilevate:")
        for e in errs:
            print(f" - {e}")
        raise SystemExit(1)
    print("✅ Tutte le verifiche statiche di RULES.md sono passate.")
