import html
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from core_utils import atomic_write_json, load_json_safe

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

STATE_FILE = "opencode_review_state.json"
PROPOSALS_FILE = "opencode_review_proposals.json"
REPORT_FILE = ".opencode_review_report.json"

REVIEW_MODE = os.environ.get("REVIEW_MODE", "auto").strip().lower() or "auto"
PROPOSAL_ID = os.environ.get("PROPOSAL_ID", "").strip()
SELECTED_OPTION = os.environ.get("SELECTED_OPTION", "").strip()
CUSTOM_INSTRUCTION = os.environ.get("CUSTOM_INSTRUCTION", "").strip()
NOTIFY_IF_EMPTY = os.environ.get("NOTIFY_IF_EMPTY", "0").strip().lower() in ("1", "true", "yes")
OPENCODE_TIMEOUT_SEC = int(os.environ.get("OPENCODE_TIMEOUT_SEC", "480"))

# Modelli gratuiti ordinati per qualità su code review / bug fixing / refactoring
PREFERRED_FREE_MODELS = [
    "opencode/deepseek-v4.1-flash-free",
    "opencode/glm-5.3-flash-free",
    "opencode/big-pickle",
    "opencode/flint-40b-free",
    "opencode/beam-free",
]

OPENROUTER_FREE_MODELS = [
    "openrouter/qwen/qwen3-coder:free",
    "openrouter/deepseek/deepseek-r1:free",
    "openrouter/deepseek/deepseek-chat-v3-0324:free",
    "openrouter/meta-llama/llama-3.3-70b-instruct:free",
]

CODE_EXTENSIONS = (".py", ".yml", ".yaml", ".sh", ".toml", ".txt")
CODE_EXACT_NAMES = ("vercel.json", "opencode.json", "requirements.txt", "pyproject.toml")
SKIP_COMMIT_MARKERS = ("[opencode-review]", "[skip ci]", "[ci skip]")
PROTECTED_STATE_FILES = {STATE_FILE, PROPOSALS_FILE}


def _run_cmd(cmd: list[str], *, timeout: int = 120, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)


def _git_output(args: list[str]) -> str:
    proc = _run_cmd(["git"] + args, timeout=30)
    if proc.returncode != 0:
        return ""
    return (proc.stdout or "").strip()


def get_head_sha() -> str:
    return _git_output(["rev-parse", "HEAD"])


def is_code_file(path_str: str) -> bool:
    p = str(path_str or "").strip().lower()
    if not p:
        return False
    base = os.path.basename(p)
    if base in CODE_EXACT_NAMES:
        return True
    if p.startswith("yt_audit_previews/") or p.startswith("output/"):
        return False
    return p.endswith(CODE_EXTENSIONS)


def get_unreviewed_commits(last_reviewed_sha: str, max_commits: int = 25) -> list[dict]:
    """Recupera le commit git non revisionate filtrando commit automatici di stato e loop OpenCode."""
    rev_range = f"{last_reviewed_sha}..HEAD" if last_reviewed_sha else f"HEAD~{max_commits}..HEAD"
    raw = _git_output(["log", rev_range, "--no-merges", f"-n{max_commits}", "--format=%H%x1f%an%x1f%s"])
    if not raw and last_reviewed_sha:
        # Se last_reviewed_sha non esiste nella history (es. force push), legge le ultime 10 commit
        raw = _git_output(["log", "-n10", "--no-merges", "--format=%H%x1f%an%x1f%s"])

    commits = []
    for line in raw.splitlines():
        parts = line.split("\x1f")
        if len(parts) < 3:
            continue
        sha, author, subject = parts[0].strip(), parts[1].strip(), parts[2].strip()
        subj_low = subject.lower()
        if any(marker in subj_low for marker in SKIP_COMMIT_MARKERS):
            continue

        files_raw = _git_output(["diff-tree", "--no-commit-id", "--name-only", "-r", sha])
        changed_files = [f.strip() for f in files_raw.splitlines() if f.strip()]
        code_files = [f for f in changed_files if is_code_file(f)]
        if not code_files:
            continue

        commits.append({
            "sha": sha,
            "short_sha": sha[:7],
            "author": author,
            "subject": subject,
            "code_files": code_files,
        })
    return commits


def build_commits_diff_context(commits: list[dict], max_chars: int = 22000) -> str:
    """Costruisce un contesto compatto con elenco commit e diff mirato ai soli file di codice."""
    if not commits:
        return ""
    lines = ["COMMIT NON REVISIONATE:"]
    touched_files = []
    for c in commits:
        lines.append(f"- {c['short_sha']} ({c['author']}): {c['subject']} | files: {', '.join(c['code_files'][:8])}")
        for f in c["code_files"]:
            if f not in touched_files:
                touched_files.append(f)

    oldest_sha = commits[-1]["sha"]
    parent_ref = f"{oldest_sha}^"
    has_parent = bool(_git_output(["rev-parse", "--verify", parent_ref]))
    diff_cmd = ["diff", f"{parent_ref}..HEAD", "--"] + touched_files[:30] if has_parent else ["show", "--stat"] + [c["sha"] for c in commits[:10]]
    diff_txt = _git_output(diff_cmd)

    header = "\n".join(lines)
    budget = max(2000, max_chars - len(header) - 80)
    if len(diff_txt) > budget:
        diff_txt = diff_txt[:budget] + "\n... [diff troncato: leggi i file completi direttamente dal workspace]"
    return f"{header}\n\nDIFF CODICE:\n```diff\n{diff_txt}\n```"


def resolve_opencode_bin() -> str:
    found = shutil.which("opencode")
    if found:
        return found
    home_bin = Path.home() / ".opencode" / "bin" / "opencode"
    if home_bin.is_file():
        return str(home_bin)
    return "opencode"


def discover_available_models(opencode_bin: str) -> list[str]:
    """Legge la lista dei modelli esposti da `opencode models` (vuota se non interrogabile)."""
    try:
        proc = _run_cmd([opencode_bin, "models"], timeout=25)
        if proc.returncode != 0:
            return []
        models = []
        for line in (proc.stdout or "").splitlines():
            tok = line.strip().split()[0] if line.strip() else ""
            if "/" in tok and not tok.startswith(("-", "#", "=")):
                models.append(tok)
        return models
    except Exception:
        return []


def select_free_review_models(available_models: list[str] | None = None) -> list[str]:
    """
    Restituisce la catena ordinata di modelli GRATUITI specializzati nella code review.
    Rispetta OPENCODE_MODEL se esplicitamente configurato.
    """
    explicit = os.environ.get("OPENCODE_MODEL", "").strip()
    has_openrouter = bool(os.environ.get("OPENROUTER_API_KEY", "").strip())
    avail_set = set(available_models or [])

    chain: list[str] = []
    if explicit:
        chain.append(explicit)

    # 1) Modelli gratuiti OpenCode Zen preferiti (filtrati sugli disponibili se discovery riuscita)
    for m in PREFERRED_FREE_MODELS:
        if m not in chain and (not avail_set or m in avail_set):
            chain.append(m)

    # 2) Altri modelli opencode/*free* scoperti dinamicamente (preferendo coder/code/deepseek/qwen/glm/minimax)
    if avail_set:
        extra_oc = [
            m for m in sorted(avail_set)
            if m.startswith("opencode/") and ("free" in m.lower() or "pickle" in m.lower() or "code" in m.lower()) and m not in chain
        ]
        extra_oc.sort(
            key=lambda x: (
                0 if any(k in x.lower() for k in ("coder", "code", "minimax", "pickle", "glm", "deepseek", "qwen")) else 1,
                x,
            )
        )
        chain.extend(extra_oc[:4])

    # 3) Modelli OpenRouter :free se OPENROUTER_API_KEY è configurata
    if has_openrouter:
        for m in OPENROUTER_FREE_MODELS:
            if m not in chain and (not avail_set or m in avail_set):
                chain.append(m)

    # Fallback finale garantito se discovery vuota
    if not chain:
        chain = list(PREFERRED_FREE_MODELS)

    return chain


def build_review_prompt(
    effective_mode: str,
    *,
    commits_context: str = "",
    proposal: dict | None = None,
    selected_option: str = "",
    custom_instruction: str = "",
) -> str:
    """Costruisce il prompt operativo per OpenCode con output strutturato in .opencode_review_report.json."""
    report_schema_instructions = f"""
AL TERMINE DEL LAVORO, SCRIVI OBBLIGATORIAMENTE IL FILE `{REPORT_FILE}` CON QUESTO SCHEMA JSON ESATTO (valido UTF-8, zero markdown):
{{
  "summary_it": "Riassunto chiaro e sintetico in italiano (max 450 caratteri) della review eseguita.",
  "applied_fixes": ["Elenco concreto di bug fix/ottimizzazioni applicati direttamente ai file"],
  "tests_reviewed": "Sintesi in italiano di come hai verificato/migliorato i test unitari",
  "decision_proposals": [
    {{
      "title": "Titolo breve della miglioria o scelta architetturale (max 80 caratteri)",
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
- NON eseguire mai `git commit`, `git push` o comandi distruttivi.
- NON toccare i file di stato runtime JSON (history.json, yt_audit_proposals.json, pending_emails.json, ai_usage_log.json, opencode_review_state.json, opencode_review_proposals.json).
- Esegui `python -m unittest discover -s tests` prima di concludere e assicurati che TUTTI i test passino al 100%.
- Applica direttamente SOLO bug fix sicuri, ottimizzazioni evidenti, refactoring non-breaking e miglioramenti ai test.
- Inserisci in `decision_proposals` (max 4 proposte, ciascuna con 2-3 opzioni chiare) SOLO le migliorie dove esistono diverse opzioni valide tra cui l'utente deve scegliere. Se non ci sono decisioni aperte, usa `"decision_proposals": []`.
"""

    if effective_mode == "apply" and proposal:
        chosen_block = ""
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
            "Sei un Senior Staff Python & AI Engineer incaricato di applicare la decisione scelta dall'utente sul repository MusicCreation.\n\n"
            f"PROPOSTA ORIGINALE:\n"
            f"- Titolo: {proposal.get('title', '')}\n"
            f"- Contesto: {proposal.get('context', '')}\n\n"
            f"{chosen_block}\n"
            "Compiti:\n"
            "1. Implementa in modo pulito, sicuro e completo la scelta/istruzione richiesta.\n"
            "2. Aggiungi o aggiorna i relativi unit test in `tests/`.\n"
            "3. Esegui `python -m unittest discover -s tests` verificando che tutta la suite passi.\n"
            + report_schema_instructions
        )

    if effective_mode == "custom" and custom_instruction:
        return (
            "Sei un Senior Staff Python & AI Engineer incaricato di eseguire la seguente istruzione personalizzata sul repository MusicCreation.\n\n"
            f"ISTRUZIONE UTENTE:\n{custom_instruction}\n\n"
            "Compiti:\n"
            "1. Analizza i file rilevanti del repository.\n"
            "2. Applica le modifiche richieste con codice pulito e test unitari aggiornati.\n"
            "3. Se trovi alternative architetturali rilevanti su cui chiedere conferma, inseriscile in `decision_proposals`.\n"
            "4. Esegui `python -m unittest discover -s tests`.\n"
            + report_schema_instructions
        )

    if effective_mode == "all":
        return (
            "Sei un Senior Staff Python & AI Code Reviewer. Esegui un AUDIT COMPLETO dell'intero repository `MusicCreation` "
            "(script root `*.py`, `vercel_bot/api/*.py`, `.github/workflows/*.yml`, `tests/*.py`).\n\n"
            "Obiettivi:\n"
            "1. Individua e correggi direttamente bug reali, edge-case, leak di risorse, errori di gestione eccezioni, sicurezza e colli di bottiglia.\n"
            "2. Ottimizza il codice Python senza rompere interfacce pubbliche né test esistenti.\n"
            "3. Rivedi i test in `tests/`: sistema eventuali test fragili e aggiungi test mirati per i bug risolti.\n"
            "4. Per miglioramenti architetturali o feature con più approcci validi, proponi 2-4 scelte chiare in `decision_proposals` con opzioni A/B/C.\n"
            "5. Esegui `python -m unittest discover -s tests` e verifica 0 errori.\n"
            + report_schema_instructions
        )

    # Default: incremental code review sulle ultime commit non revisionate
    return (
        "Sei un Senior Staff Python & AI Code Reviewer. Esegui una CODE REVIEW approfondita delle seguenti commit recenti "
        "non ancora revisionate del repository `MusicCreation`.\n\n"
        f"{commits_context}\n\n"
        "Obiettivi:\n"
        "1. Verifica attentamente i file modificati nelle commit sopra (leggendoli per intero se serve contesto).\n"
        "2. Applica direttamente bug fixing sicuri, migliorie di leggibilità/robustezza/performance e correggi eventuali mancanze nei test unitari.\n"
        "3. Se emergono scelte di design/ottimizzazione con più strade possibili, mettile in `decision_proposals` con opzioni A/B/C.\n"
        "4. Esegui `python -m unittest discover -s tests` e verifica che tutta la suite passi.\n"
        + report_schema_instructions
    )


def run_opencode_with_fallback(prompt: str, models: list[str], opencode_bin: str) -> tuple[bool, str, str]:
    """Esegue `opencode run -m <model>` provando la catena di modelli gratuiti fino al primo successo."""
    env = os.environ.copy()
    env.setdefault("OPENCODE_PERMISSION", '{"*":"allow"}')
    last_err = ""

    for model in models:
        print(f"🤖 [OpenCode] Avvio con modello gratuito: {model}")
        if os.path.exists(REPORT_FILE):
            try:
                os.remove(REPORT_FILE)
            except OSError:
                pass
        try:
            proc = _run_cmd(
                [opencode_bin, "run", "-m", model, prompt],
                timeout=OPENCODE_TIMEOUT_SEC,
                env=env,
            )
            combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            if proc.returncode == 0 and (os.path.exists(REPORT_FILE) or combined):
                return True, model, combined
            last_err = f"{model} (rc={proc.returncode}): {combined[-350:]}"
            print(f"[!] [OpenCode] Modello {model} fallito: {last_err[:220]}")
        except subprocess.TimeoutExpired:
            last_err = f"{model}: timeout ({OPENCODE_TIMEOUT_SEC}s)"
            print(f"[!] [OpenCode] Timeout su {model}, provo prossimo modello...")
        except FileNotFoundError as exc:
            return False, "", f"CLI opencode non trovata ({exc})"
        except Exception as exc:
            last_err = f"{model}: {exc}"
            print(f"[!] [OpenCode] Errore su {model}: {exc}")

    return False, "", last_err or "Nessun modello gratuito disponibile"


def parse_review_report(stdout_text: str = "") -> dict:
    """Legge .opencode_review_report.json o estrae un blocco JSON da stdout come fallback."""
    default = {
        "summary_it": "Review completata da OpenCode.",
        "applied_fixes": [],
        "tests_reviewed": "",
        "decision_proposals": [],
    }
    raw_data = None
    if os.path.exists(REPORT_FILE):
        try:
            raw_data = json.loads(Path(REPORT_FILE).read_text(encoding="utf-8"))
        except Exception:
            raw_data = None

    if raw_data is None and stdout_text:
        m = re.search(r"\{[\s\S]*\"summary_it\"[\s\S]*\}", stdout_text)
        if m:
            try:
                raw_data = json.loads(m.group(0))
            except Exception:
                raw_data = None

    if not isinstance(raw_data, dict):
        return default

    proposals_clean = []
    for item in (raw_data.get("decision_proposals") or [])[:4]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:90]
        context = str(item.get("context") or "").strip()[:300]
        opts = []
        for idx, o in enumerate(item.get("options") or []):
            if not isinstance(o, dict):
                continue
            key = str(o.get("key") or chr(65 + idx)).strip().upper()[:2]
            lbl = str(o.get("label") or f"Opzione {key}").strip()[:40]
            desc = str(o.get("description") or "").strip()[:220]
            if lbl:
                opts.append({"key": key, "label": lbl, "description": desc})
            if len(opts) >= 4:
                break
        if title and len(opts) >= 2:
            rec = str(item.get("recommended") or opts[0]["key"]).strip().upper()
            if rec not in {o["key"] for o in opts}:
                rec = opts[0]["key"]
            proposals_clean.append({
                "title": title,
                "context": context,
                "options": opts,
                "recommended": rec,
            })

    return {
        "summary_it": str(raw_data.get("summary_it") or default["summary_it"]).strip()[:600],
        "applied_fixes": [str(x).strip()[:200] for x in (raw_data.get("applied_fixes") or []) if str(x).strip()][:12],
        "tests_reviewed": str(raw_data.get("tests_reviewed") or "").strip()[:300],
        "decision_proposals": proposals_clean,
    }


def run_unit_tests_gate() -> tuple[bool, str]:
    """Esegue l'intera suite unit test del repo come safety gate prima del push."""
    proc = _run_cmd(["python3", "-m", "unittest", "discover", "-s", "tests"], timeout=180)
    out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    return proc.returncode == 0, out[-1800:]


def get_modified_code_files() -> list[str]:
    """Elenca i file modificati/nuovi nel working tree escludendo report temporanei e file di stato."""
    raw = _git_output(["status", "--porcelain"])
    changed = []
    for line in raw.splitlines():
        if len(line) < 4:
            continue
        fpath = line[3:].strip().strip('"')
        if " -> " in fpath:
            fpath = fpath.split(" -> ", 1)[1].strip().strip('"')
        if not fpath or fpath == REPORT_FILE or fpath in PROTECTED_STATE_FILES:
            continue
        changed.append(fpath)
    return changed


def rollback_working_tree_code() -> None:
    """Ripristina le modifiche al codice se la test suite non passa, preservando i file di stato."""
    _run_cmd(["git", "checkout", "--", "."], timeout=30)
    raw = _git_output(["status", "--porcelain"])
    for line in raw.splitlines():
        if line.startswith("?? "):
            fpath = line[3:].strip().strip('"')
            if fpath and fpath not in PROTECTED_STATE_FILES and fpath != REPORT_FILE:
                p = Path(fpath)
                try:
                    if p.is_file():
                        p.unlink()
                    elif p.is_dir():
                        shutil.rmtree(p)
                except OSError:
                    pass


def tg_send(text: str, reply_markup: dict | None = None) -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text[:3950],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json=payload,
            timeout=15,
        )
        if not r.ok:
            payload.pop("parse_mode", None)
            requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                json=payload,
                timeout=15,
            )
    except Exception as exc:
        print(f"[!] Errore invio Telegram: {exc}")


def build_proposal_telegram_card(prop: dict) -> tuple[str, dict]:
    """Costruisce scheda Telegram leggibile con pulsanti opzione + pulsante campo testo aperto."""
    pid = prop["id"]
    rec_key = str(prop.get("recommended") or "").upper()
    lines = [
        f"🧭 <b>OpenCode — Scelta Richiesta</b> (<code>{html.escape(pid)}</code>)",
        f"<b>{html.escape(prop['title'])}</b>",
    ]
    if prop.get("context"):
        lines.append(f"<i>{html.escape(prop['context'])}</i>")
    lines.append("")

    kb_rows = []
    num_icons = {"A": "1️⃣", "B": "2️⃣", "C": "3️⃣", "D": "4️⃣"}
    for opt in prop.get("options") or []:
        k = str(opt.get("key") or "A").upper()
        lbl = str(opt.get("label") or f"Opzione {k}")
        desc = str(opt.get("description") or "")
        star = " ⭐ <i>(consigliata)</i>" if k == rec_key else ""
        icon = num_icons.get(k, "🔹")
        lines.append(f"{icon} <b>{html.escape(k)} — {html.escape(lbl)}</b>{star}\n   {html.escape(desc)}")
        btn_txt = f"{icon} {k}: {lbl}"[:36]
        kb_rows.append([{"text": btn_txt, "callback_data": f"oc_opt:{pid}:{k}"}])

    kb_rows.append([{"text": "✍️ Istruzione personalizzata (campo aperto)", "callback_data": f"oc_custom:{pid}"}])
    kb_rows.append([{"text": "⏭️ Ignora proposta", "callback_data": f"oc_skip:{pid}"}])

    lines.append(
        "\n💬 <i>Tocca un'opzione, premi <b>Istruzione personalizzata</b> oppure rispondi direttamente a questo messaggio con le tue indicazioni.</i>"
    )
    return "\n".join(lines)[:3900], {"inline_keyboard": kb_rows}


def main():
    state = load_json_safe(STATE_FILE, {})
    if not isinstance(state, dict):
        state = {}
    proposals = load_json_safe(PROPOSALS_FILE, [])
    if not isinstance(proposals, list):
        proposals = []

    head_sha = get_head_sha()
    initialized = bool(state.get("initialized")) and bool(state.get("last_reviewed_sha"))

    effective_mode = REVIEW_MODE
    if effective_mode in ("auto", "incremental") and not initialized:
        effective_mode = "all"
        print("🚀 [OpenCode] Primo run rilevato: eseguo analisi completa dell'intero repository (mode=all).")

    target_proposal = None
    commits = []
    commits_context = ""

    if effective_mode == "apply":
        target_proposal = next((p for p in proposals if str(p.get("id")) == PROPOSAL_ID), None)
        if not target_proposal:
            tg_send(f"❌ <b>OpenCode Apply:</b> proposta <code>{html.escape(PROPOSAL_ID)}</code> non trovata.")
            return
    elif effective_mode in ("auto", "incremental"):
        commits = get_unreviewed_commits(str(state.get("last_reviewed_sha") or ""))
        if not commits:
            print("✅ [OpenCode] Nessuna nuova commit di codice da revisionare.")
            if head_sha:
                state["last_reviewed_sha"] = head_sha
                state["last_review_at"] = datetime.now(timezone.utc).isoformat()
                atomic_write_json(STATE_FILE, state)
            if NOTIFY_IF_EMPTY:
                tg_send(
                    f"✅ <b>OpenCode Review:</b> nessuna nuova commit di codice da revisionare "
                    f"(allineato a <code>{html.escape(head_sha[:7])}</code>).\n"
                    f"<i>Usa <code>/review all</code> per forzare la revisione completa del repository.</i>"
                )
            return
        commits_context = build_commits_diff_context(commits)
        print(f"🔎 [OpenCode] Trovate {len(commits)} commit di codice non revisionate.")

    opencode_bin = resolve_opencode_bin()
    avail = discover_available_models(opencode_bin)
    free_models = select_free_review_models(avail)
    print(f"🧠 [OpenCode] Catena modelli gratuiti: {', '.join(free_models[:5])}")

    prompt = build_review_prompt(
        effective_mode,
        commits_context=commits_context,
        proposal=target_proposal,
        selected_option=SELECTED_OPTION,
        custom_instruction=CUSTOM_INSTRUCTION,
    )

    ok_run, used_model, stdout_txt = run_opencode_with_fallback(prompt, free_models, opencode_bin)
    if not ok_run:
        tg_send(
            f"❌ <b>OpenCode Review fallita</b> (mode=<code>{html.escape(effective_mode)}</code>)\n"
            f"<code>{html.escape(stdout_txt[:350])}</code>"
        )
        if target_proposal:
            target_proposal["status"] = "error"
            atomic_write_json(PROPOSALS_FILE, proposals)
        return

    report = parse_review_report(stdout_txt)
    if os.path.exists(REPORT_FILE):
        try:
            os.remove(REPORT_FILE)
        except OSError:
            pass

    # Safety Gate: verifica che tutta la suite unit test passi dopo le modifiche
    changed_files = get_modified_code_files()
    tests_ok = True
    tests_note = "Nessuna modifica ai file di codice."
    rolled_back = False

    if changed_files:
        tests_ok, test_out = run_unit_tests_gate()
        if not tests_ok:
            print("⚠️ [OpenCode] Test falliti dopo le modifiche: avvio 1 pass di auto-riparazione...")
            heal_prompt = (
                "Le modifiche appena applicate hanno rotto alcuni test unitari. "
                "Correggi subito il codice o i test finché `python -m unittest discover -s tests` passa al 100%, "
                "senza fare git commit/push.\n\nOUTPUT ERRORE TEST:\n"
                f"```\n{test_out}\n```"
            )
            run_opencode_with_fallback(heal_prompt, [used_model] + [m for m in free_models if m != used_model][:2], opencode_bin)
            if os.path.exists(REPORT_FILE):
                try:
                    os.remove(REPORT_FILE)
                except OSError:
                    pass
            tests_ok, test_out = run_unit_tests_gate()

        if tests_ok:
            tests_note = f"✅ Suite unit test verde ({len(changed_files)} file aggiornati)"
        else:
            rollback_working_tree_code()
            changed_files = []
            rolled_back = True
            tests_note = f"⚠️ Modifiche annullate (rollback automatico: test falliti)\n<code>{html.escape(test_out[-240:])}</code>"

    # Aggiorna stato e proposte
    now_iso = datetime.now(timezone.utc).isoformat()
    if target_proposal:
        target_proposal["status"] = "applied" if tests_ok else "error"
        target_proposal["applied_at"] = now_iso
        target_proposal["model_used"] = used_model

    new_prop_records = []
    ts = int(time.time())
    for idx, dec in enumerate(report.get("decision_proposals") or [], start=1):
        rec = {
            "id": f"oc_{ts}_{idx}",
            "status": "pending",
            "created_at": now_iso,
            "mode": effective_mode,
            "model_used": used_model,
            "title": dec["title"],
            "context": dec["context"],
            "options": dec["options"],
            "recommended": dec["recommended"],
        }
        proposals.append(rec)
        new_prop_records.append(rec)

    if len(proposals) > 60:
        proposals = proposals[-60:]

    if effective_mode in ("all", "auto", "incremental"):
        state["initialized"] = True
        if head_sha:
            state["last_reviewed_sha"] = head_sha
    state["last_review_at"] = now_iso
    state["last_mode"] = effective_mode
    state["model_used"] = used_model
    state["total_reviews"] = int(state.get("total_reviews") or 0) + 1

    atomic_write_json(STATE_FILE, state)
    atomic_write_json(PROPOSALS_FILE, proposals)

    # Notifica riepilogo su Telegram
    mode_lbl = {
        "all": "Audit Completo Repo",
        "incremental": f"Review {len(commits)} Commit",
        "auto": f"Review {len(commits)} Commit",
        "apply": f"Applicazione {PROPOSAL_ID}",
        "custom": "Istruzione Personalizzata",
    }.get(effective_mode, effective_mode)

    summary_lines = [
        f"🛠️ <b>OpenCode — {html.escape(mode_lbl)}</b>",
        f"🧠 Modello free: <code>{html.escape(used_model)}</code>",
        f"🧪 {tests_note}",
        "",
        f"📝 {html.escape(report['summary_it'])}",
    ]
    if report["applied_fixes"] and not rolled_back:
        summary_lines.append("\n<b>Fix &amp; migliorie applicati:</b>")
        for fx in report["applied_fixes"][:6]:
            summary_lines.append(f"• {html.escape(fx)}")
    if changed_files:
        summary_lines.append(f"\n📁 <b>File modificati:</b> <code>{html.escape(', '.join(changed_files[:10]))}</code>")
    if report["tests_reviewed"]:
        summary_lines.append(f"\n🔬 <b>Test:</b> {html.escape(report['tests_reviewed'])}")
    if new_prop_records:
        summary_lines.append(f"\n🧭 <b>Proposte con opzioni da scegliere:</b> {len(new_prop_records)} (vedi schede sotto)")

    tg_send("\n".join(summary_lines))

    for rec in new_prop_records:
        card_html, markup = build_proposal_telegram_card(rec)
        tg_send(card_html, reply_markup=markup)

    print(
        f"✅ [OpenCode] Completato mode={effective_mode} | model={used_model} | "
        f"files={len(changed_files)} | proposals={len(new_prop_records)}"
    )


if __name__ == "__main__":
    main()
