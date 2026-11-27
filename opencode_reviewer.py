import html
import json
import math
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
OPENCODE_TIMEOUT_SEC = int(os.environ.get("OPENCODE_TIMEOUT_SEC", "240"))

# Solo fallback di emergenza se `opencode models` e OpenRouter non sono raggiungibili
FALLBACK_FREE_MODELS = [
    "opencode/deepseek-v4.1-flash-free",
    "opencode/glm-5.3-flash-free",
    "opencode/big-pickle",
    "opencode/flint-40b-free",
    "opencode/beam-free",
]

CODE_EXTENSIONS = (".py", ".yml", ".yaml", ".sh", ".toml", ".txt")
CODE_EXACT_NAMES = ("vercel.json", "opencode.json", "requirements.txt", "pyproject.toml")
SKIP_COMMIT_MARKERS = ("[opencode-review]", "[skip ci]", "[ci skip]")
PROTECTED_STATE_FILES = {STATE_FILE, PROPOSALS_FILE}


def _run_cmd(cmd: list[str], *, timeout: int = 120, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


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
    """Legge i modelli esposti da `opencode models` a runtime."""
    try:
        proc = _run_cmd([opencode_bin, "models"], timeout=25)
        if proc.returncode != 0:
            return []
        models = []
        for line in (proc.stdout or "").splitlines():
            tok = line.strip().split()[0] if line.strip() else ""
            if "/" in tok and not tok.startswith(("-", "#", "=")):
                models.append(tok)
        return list(dict.fromkeys(models))
    except Exception:
        return []


def fetch_openrouter_free_metadata(timeout: int = 8) -> dict[str, dict]:
    """Interroga il catalogo live OpenRouter per scoprire contesto reale dei modelli :free (costo 0)."""
    if not os.environ.get("OPENROUTER_API_KEY", "").strip():
        return {}
    try:
        r = requests.get("https://openrouter.ai/api/v1/models", timeout=timeout)
        if not r.ok:
            return {}
        items = (r.json() or {}).get("data") or []
        out: dict[str, dict] = {}
        for m in items:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or "").strip()
            pricing = m.get("pricing") or {}
            try:
                p_in = float(pricing.get("prompt", "1") or 0.0)
                p_out = float(pricing.get("completion", "1") or 0.0)
            except (TypeError, ValueError):
                p_in, p_out = 1.0, 1.0
            if not mid or not (mid.endswith(":free") or (p_in == 0.0 and p_out == 0.0)):
                continue
            out[f"openrouter/{mid}"] = {
                "context_length": int(m.get("context_length") or 0),
                "name": str(m.get("name") or mid),
            }
        return out
    except Exception:
        return {}


def is_free_model_id(model_id: str, has_openrouter: bool = False) -> bool:
    """Identifica se un modello e gratuito e utilizzabile con le credenziali correnti."""
    low = str(model_id or "").strip().lower()
    if not low or "/" not in low:
        return False
    if low.startswith("opencode/"):
        return ("free" in low) or ("big-pickle" in low) or ("grok-code" in low)
    if low.startswith("openrouter/"):
        return has_openrouter and low.endswith(":free")
    return False


def _hours_since_iso(iso_str: str, now_utc: datetime | None = None) -> float | None:
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        now = now_utc or datetime.now(timezone.utc)
        return max(0.0, (now - dt).total_seconds() / 3600.0)
    except Exception:
        return None


def _estimate_model_capability_score(
    model_id: str,
    *,
    effective_mode: str = "incremental",
    context_chars: int = 0,
    metadata: dict | None = None,
) -> float:
    """Valuta dinamicamente idoneita del modello per coding/review in base a metadati e famiglia."""
    low = model_id.lower()
    score = 50.0

    # Affinita per code review / coding / reasoning
    if any(k in low for k in ("coder", "codestral", "devstral", "code")):
        score += 18.0
    if any(k in low for k in ("deepseek", "qwen3", "qwen-2.5", "qwen2.5", "glm-5", "glm-4", "minimax")):
        score += 14.0
    if any(k in low for k in ("r1", "v4", "v3", "flash", "thinking", "reason")):
        score += 6.0
    if "big-pickle" in low:
        score += 9.0
    if "flint" in low:
        score += 5.0
    if "beam" in low:
        score += 2.0

    # Penalizza modelli piccoli/vision-only non pensati per code review
    if any(k in low for k in ("vl", "vision", "audio", "tts", "whisper", "embed", "3b", "4b", "7b", "8b")):
        score -= 18.0

    # Finestra di contesto reale (da metadati OpenRouter o nota da famiglia)
    ctx_len = int((metadata or {}).get("context_length") or 0)
    if ctx_len == 0:
        if "deepseek-v4" in low or "glm-5" in low:
            ctx_len = 1_000_000
        elif "big-pickle" in low or "qwen3" in low:
            ctx_len = 200_000
        else:
            ctx_len = 128_000

    heavy_ctx = (effective_mode == "all") or (context_chars >= 15000)
    if heavy_ctx:
        if ctx_len >= 500_000:
            score += 14.0
        elif ctx_len >= 200_000:
            score += 7.0
        elif ctx_len < 64_000:
            score -= 12.0
    else:
        if "flash" in low:
            score += 5.0

    # Leggera preferenza per provider nativo OpenCode (meno salti di rate-limit)
    if low.startswith("opencode/"):
        score += 4.0

    return round(score, 2)


def _compute_history_adjustment(
    model_id: str,
    model_stats: dict | None,
    total_runs_all: int,
    now_utc: datetime | None = None,
) -> tuple[float, str]:
    """Calcola bonus/malus dinamico da storico esecuzioni reali + esplorazione UCB per nuovi modelli."""
    stats = (model_stats or {}).get(model_id)
    if not isinstance(stats, dict) or int(stats.get("runs") or 0) <= 0:
        # Bonus esplorazione per provare modelli gratuiti nuovi scoperti a runtime
        explore_bonus = 7.5 if total_runs_all >= 2 else 3.0
        return explore_bonus, "nuovo candidato (esplorazione)"

    runs = int(stats.get("runs") or 0)
    successes = int(stats.get("successes") or 0)
    tests_passed = int(stats.get("tests_passed") or 0)
    avg_dur = float(stats.get("avg_duration_s") or 0.0)

    # Media bayesiana (smoothing con prior neutro 0.65) per evitare oscillazioni su 1 solo run
    success_rate = (successes + 1.3) / (runs + 2.0)
    test_rate = (tests_passed + 1.3) / (runs + 2.0)
    perf_delta = ((success_rate - 0.65) * 35.0) + ((test_rate - 0.65) * 20.0)

    # Bonus/malus velocita
    if avg_dur > 0:
        if avg_dur < 60:
            perf_delta += 4.0
        elif avg_dur > 240:
            perf_delta -= 6.0

    # Piccolo termine UCB per non far sparire del tutto modelli usati poco
    ucb_bonus = min(6.0, 2.5 * math.sqrt(math.log(max(2, total_runs_all + 1)) / runs))
    perf_delta += ucb_bonus

    # Cooldown automatico se il modello ha fallito nelle ultime 24h
    err_hrs = _hours_since_iso(str(stats.get("last_error_at") or ""), now_utc=now_utc)
    if err_hrs is not None and err_hrs < 24.0:
        cooldown_pen = 35.0 * (1.0 - (err_hrs / 24.0))
        perf_delta -= cooldown_pen
        return round(perf_delta, 2), f"cooldown errore ({err_hrs:.0f}h fa)"

    return round(perf_delta, 2), f"storico {successes}/{runs} ok"


def _llm_rerank_top_candidates(
    ranked_candidates: list[dict],
    effective_mode: str,
    context_summary: str,
) -> tuple[list[str], str]:
    """
    Meta-selector AI opzionale a runtime (usa ai_config.LITE_MODEL + thinking_budget=0).
    Sceglie il miglior modello tra i top 6 candidati live per il task corrente e spiega il perche in 1 riga.
    """
    api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
    if not api_key or len(ranked_candidates) < 2:
        return [c["model"] for c in ranked_candidates], ""
    if os.environ.get("OPENCODE_LLM_ROUTER", "1").strip().lower() in ("0", "false", "no", "off"):
        return [c["model"] for c in ranked_candidates], ""

    try:
        from google import genai
        from pydantic import BaseModel, Field
        import ai_config

        class RuntimeModelChoice(BaseModel):
            ordered_models: list[str] = Field(description="Lista ordinata dal migliore al peggiore usando ESATTAMENTE gli ID forniti.")
            reason_it: str = Field(description="Motivazione sintetica in italiano (max 120 char) della scelta del primo modello.")

        top_pool = ranked_candidates[:6]
        pool_payload = [
            {
                "model": c["model"],
                "score": c["score"],
                "context_length": c.get("context_length", 0),
                "history": c.get("history_note", ""),
            }
            for c in top_pool
        ]
        prompt = (
            f"Task code review OpenCode: mode={effective_mode} | {context_summary[:300]}\n"
            f"Candidati GRATUITI disponibili ora:\n{json.dumps(pool_payload, ensure_ascii=False)}\n"
            "Ordina dal migliore al peggiore per qualita di code review Python, bug fixing, affidabilita e gestione contesto."
        )
        cfg = ai_config.build_genai_config(
            system_instruction="Router tecnico di modelli LLM gratuiti per code review Python. Restituisci solo JSON valido usando esattamente gli ID modello in input.",
            response_schema=RuntimeModelChoice,
            temperature=0.2,
            thinking_budget=0,
        )
        client = genai.Client(api_key=api_key)
        resp, _ = ai_config.generate_with_fallback(
            client, ai_config.LITE_MODEL, prompt, config=cfg, fallback_model=ai_config.TEXT_MODEL
        )
        choice = resp.parsed if resp.parsed is not None else RuntimeModelChoice.model_validate_json(resp.text)
        valid_ids = {c["model"] for c in ranked_candidates}
        ordered = []
        for m in choice.ordered_models:
            if m in valid_ids and m not in ordered:
                ordered.append(m)
        for c in ranked_candidates:
            if c["model"] not in ordered:
                ordered.append(c["model"])
        return ordered, str(choice.reason_it or "").strip()[:140]
    except Exception as exc:
        print(f"[OpenCode Router] Meta-selector AI saltato ({str(exc)[:100]}), uso ranking live deterministico-adattivo.")
        return [c["model"] for c in ranked_candidates], ""


def interleave_by_provider(models: list[str]) -> list[str]:
    """Alterna modelli di provider diversi (es. opencode/* e openrouter/*) per resistere a outage di un singolo provider."""
    buckets: dict[str, list[str]] = {}
    order: list[str] = []
    for m in models:
        prov = m.split("/", 1)[0] if "/" in m else "other"
        if prov not in buckets:
            buckets[prov] = []
            order.append(prov)
        buckets[prov].append(m)

    if len(order) <= 1:
        return list(models)

    out: list[str] = []
    while any(buckets[k] for k in order):
        for k in order:
            if buckets[k]:
                out.append(buckets[k].pop(0))
    return out


def build_repo_python_inventory(max_files: int = 30) -> str:
    """Genera una mappa compatta dei principali file Python del repo (nome + righe) per evitare esplorazioni lente."""
    entries = []
    for path in list(Path(".").glob("*.py")) + list(Path("vercel_bot/api").glob("*.py")):
        if not path.is_file():
            continue
        try:
            n_lines = sum(1 for _ in path.open("r", encoding="utf-8", errors="ignore"))
        except OSError:
            n_lines = 0
        entries.append((n_lines, path.as_posix()))
    entries.sort(reverse=True)
    lines = [f"- {fp} ({nl} righe)" for nl, fp in entries[:max_files]]
    return "\n".join(lines)


def select_best_models_runtime(
    available_models: list[str] | None = None,
    *,
    effective_mode: str = "incremental",
    context_chars: int = 0,
    context_summary: str = "",
    state: dict | None = None,
    openrouter_meta: dict[str, dict] | None = None,
    use_llm_router: bool = True,
    now_utc: datetime | None = None,
) -> tuple[list[str], str]:
    """
    Scelta dinamica a runtime della catena di modelli gratuiti:
    - Discovery live (opencode models + catalogo OpenRouter :free)
    - Scoring su task/contesto + storico performance reale + cooldown errori + esplorazione nuovi modelli
    - Meta-selezione AI opzionale sui top candidati
    """
    explicit = os.environ.get("OPENCODE_MODEL", "").strip()
    has_openrouter = bool(os.environ.get("OPENROUTER_API_KEY", "").strip())
    or_meta = openrouter_meta if openrouter_meta is not None else (fetch_openrouter_free_metadata() if has_openrouter else {})

    raw_pool: list[str] = []
    for m in (available_models or []):
        if is_free_model_id(m, has_openrouter=has_openrouter) and m not in raw_pool:
            raw_pool.append(m)

    # Aggiunge eventuali modelli :free scoperti su OpenRouter live (se non gia presenti)
    if has_openrouter and or_meta:
        avail_set = set(available_models or [])
        for m in or_meta.keys():
            if m not in raw_pool and (not avail_set or m in avail_set or any(a.startswith("openrouter/") for a in avail_set)):
                raw_pool.append(m)

    if not raw_pool:
        raw_pool = list(FALLBACK_FREE_MODELS)

    model_stats = (state or {}).get("model_stats") if isinstance((state or {}).get("model_stats"), dict) else {}
    total_runs_all = sum(int(v.get("runs") or 0) for v in model_stats.values() if isinstance(v, dict))

    scored: list[dict] = []
    for m in raw_pool:
        meta = or_meta.get(m) or {}
        cap_score = _estimate_model_capability_score(
            m, effective_mode=effective_mode, context_chars=context_chars, metadata=meta
        )
        hist_delta, hist_note = _compute_history_adjustment(m, model_stats, total_runs_all, now_utc=now_utc)
        total_score = round(cap_score + hist_delta, 2)
        scored.append({
            "model": m,
            "score": total_score,
            "context_length": int(meta.get("context_length") or 0),
            "history_note": hist_note,
        })

    scored.sort(key=lambda x: (x["score"], x["context_length"]), reverse=True)

    reason = ""
    if use_llm_router and not explicit:
        ordered, reason = _llm_rerank_top_candidates(scored, effective_mode, context_summary)
    else:
        ordered = [c["model"] for c in scored]

    if explicit:
        ordered = [explicit] + [m for m in ordered if m != explicit]
        reason = "override manuale OPENCODE_MODEL"
    else:
        ordered = interleave_by_provider(ordered)
        if not reason and scored:
            top = scored[0]
            reason = f"score runtime {top['score']} ({top['history_note']})"

    return ordered[:10], reason


def select_free_review_models(available_models: list[str] | None = None) -> list[str]:
    """Wrapper retrocompatibile per i test e i chiamanti esistenti."""
    models, _ = select_best_models_runtime(
        available_models,
        effective_mode="incremental",
        openrouter_meta={},
        use_llm_router=False,
    )
    return models


def record_model_outcome(
    state: dict,
    model_id: str,
    *,
    ok: bool,
    tests_ok: bool,
    duration_s: float,
    error_msg: str = "",
) -> None:
    """Aggiorna le statistiche storiche del modello in opencode_review_state.json per l'apprendimento continuo."""
    if not model_id:
        return
    stats_map = state.setdefault("model_stats", {})
    if not isinstance(stats_map, dict):
        stats_map = {}
        state["model_stats"] = stats_map

    rec = stats_map.setdefault(
        model_id,
        {"runs": 0, "successes": 0, "failures": 0, "tests_passed": 0, "avg_duration_s": 0.0, "last_used_at": "", "last_error_at": ""},
    )
    prev_runs = int(rec.get("runs") or 0)
    new_runs = prev_runs + 1
    rec["runs"] = new_runs
    if ok:
        rec["successes"] = int(rec.get("successes") or 0) + 1
    else:
        rec["failures"] = int(rec.get("failures") or 0) + 1
    if ok and tests_ok:
        rec["tests_passed"] = int(rec.get("tests_passed") or 0) + 1

    prev_avg = float(rec.get("avg_duration_s") or 0.0)
    rec["avg_duration_s"] = round(((prev_avg * prev_runs) + max(0.0, float(duration_s))) / new_runs, 1)

    now_iso = datetime.now(timezone.utc).isoformat()
    rec["last_used_at"] = now_iso
    if not ok or not tests_ok:
        rec["last_error_at"] = now_iso
        if error_msg:
            rec["last_error"] = str(error_msg)[:140]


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
        inventory = build_repo_python_inventory(max_files=28)
        return (
            "Sei un Senior Staff Python & AI Code Reviewer. Esegui un AUDIT MIRATO E RAPIDO del repository `MusicCreation`.\n\n"
            "MAPPA FILE PYTHON PRINCIPALI:\n"
            f"{inventory}\n\n"
            "Obiettivi (rispetta il budget di tempo ~2-3 minuti):\n"
            "1. NON leggere file JSON di dati/log o cartelle output/previews: ispeziona SOLO i 5-7 moduli Python più critici dalla mappa sopra.\n"
            "2. Applica direttamente 2-4 bug fix reali o ottimizzazioni sicure ad alto impatto senza rompere le firme esistenti.\n"
            "3. Aggiungi o aggiorna i test unitari relativi ai fix applicati ed esegui `python3 -m unittest discover -s tests`.\n"
            "4. Per miglioramenti più ampi o scelte architetturali con più strade valide, inserisci 2-3 proposte con opzioni A/B/C in `decision_proposals`.\n"
            f"5. Scrivi subito `{REPORT_FILE}` non appena i test sono verdi.\n"
            + report_schema_instructions
        )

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


def run_opencode_with_fallback(
    prompt: str,
    models: list[str],
    opencode_bin: str,
    *,
    state: dict | None = None,
) -> tuple[bool, str, str, float]:
    """Esegue `opencode run -m <model>` provando la catena dinamica di modelli gratuiti e tracciando eventuali fallimenti."""
    env = os.environ.copy()
    env.setdefault("OPENCODE_PERMISSION", '{"*":"allow"}')
    last_err = ""

    for model in models:
        print(f"🤖 [OpenCode] Avvio con modello scelto a runtime: {model}")
        if os.path.exists(REPORT_FILE):
            try:
                os.remove(REPORT_FILE)
            except OSError:
                pass
        t0 = time.monotonic()
        try:
            proc = _run_cmd(
                [opencode_bin, "run", "-m", model, prompt],
                timeout=OPENCODE_TIMEOUT_SEC,
                env=env,
            )
            dur = round(time.monotonic() - t0, 1)
            combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            if proc.returncode == 0 and (os.path.exists(REPORT_FILE) or combined):
                return True, model, combined, dur
            last_err = f"{model} (rc={proc.returncode}): {combined[-350:]}"
            print(f"[!] [OpenCode] Modello {model} fallito ({dur}s): {last_err[:220]}")
            if state is not None:
                record_model_outcome(state, model, ok=False, tests_ok=False, duration_s=dur, error_msg=last_err)
        except subprocess.TimeoutExpired:
            dur = float(OPENCODE_TIMEOUT_SEC)
            last_err = f"{model}: timeout ({OPENCODE_TIMEOUT_SEC}s)"
            print(f"[!] [OpenCode] Timeout su {model}, passo al modello successivo...")
            if state is not None:
                record_model_outcome(state, model, ok=False, tests_ok=False, duration_s=dur, error_msg=last_err)
        except FileNotFoundError as exc:
            return False, "", f"CLI opencode non trovata ({exc})", 0.0
        except Exception as exc:
            dur = round(time.monotonic() - t0, 1)
            last_err = f"{model}: {exc}"
            print(f"[!] [OpenCode] Errore su {model}: {exc}")
            if state is not None:
                record_model_outcome(state, model, ok=False, tests_ok=False, duration_s=dur, error_msg=last_err)

    return False, "", last_err or "Nessun modello gratuito disponibile", 0.0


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
    ctx_summary = (
        f"Audit completo repository Python"
        if effective_mode == "all"
        else (
            f"Apply proposta: {(target_proposal or {}).get('title', '')}"
            if effective_mode == "apply"
            else (
                f"Istruzione custom: {CUSTOM_INSTRUCTION[:140]}"
                if effective_mode == "custom"
                else f"{len(commits)} commit, diff {len(commits_context)} char"
            )
        )
    )
    free_models, selection_reason = select_best_models_runtime(
        avail,
        effective_mode=effective_mode,
        context_chars=len(commits_context),
        context_summary=ctx_summary,
        state=state,
    )
    has_oc_key = bool(os.environ.get("OPENCODE_API_KEY", "").strip())
    has_or_key = bool(os.environ.get("OPENROUTER_API_KEY", "").strip())
    print(f"🔑 [OpenCode] Auth attiva: OPENCODE_API_KEY={'sì' if has_oc_key else 'no'} | OPENROUTER_API_KEY={'sì' if has_or_key else 'no'} | scoperti={len(avail)}")
    print(f"🧠 [OpenCode] Scelta dinamica a runtime ({selection_reason}): {', '.join(free_models[:6])}")

    prompt = build_review_prompt(
        effective_mode,
        commits_context=commits_context,
        proposal=target_proposal,
        selected_option=SELECTED_OPTION,
        custom_instruction=CUSTOM_INSTRUCTION,
    )

    ok_run, used_model, stdout_txt, run_dur = run_opencode_with_fallback(prompt, free_models, opencode_bin, state=state)
    if not ok_run:
        atomic_write_json(STATE_FILE, state)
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
            run_opencode_with_fallback(
                heal_prompt, [used_model] + [m for m in free_models if m != used_model][:2], opencode_bin
            )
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

    # Registra esito reale del modello nello storico per migliorare le scelte future
    record_model_outcome(
        state,
        used_model,
        ok=True,
        tests_ok=tests_ok,
        duration_s=run_dur,
        error_msg="" if tests_ok else "unit tests failed (rollback)",
    )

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
    state["last_selection_reason"] = selection_reason
    state["total_reviews"] = int(state.get("total_reviews") or 0) + 1

    atomic_write_json(STATE_FILE, state)
    atomic_write_json(PROPOSALS_FILE, proposals)

    mode_lbl = {
        "all": "Audit Completo Repo",
        "incremental": f"Review {len(commits)} Commit",
        "auto": f"Review {len(commits)} Commit",
        "apply": f"Applicazione {PROPOSAL_ID}",
        "custom": "Istruzione Personalizzata",
    }.get(effective_mode, effective_mode)

    reason_suffix = f" <i>({html.escape(selection_reason)})</i>" if selection_reason else ""
    summary_lines = [
        f"🛠️ <b>OpenCode — {html.escape(mode_lbl)}</b>",
        f"🧠 Modello runtime: <code>{html.escape(used_model)}</code>{reason_suffix}",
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
        f"✅ [OpenCode] Completato mode={effective_mode} | model={used_model} ({run_dur}s) | "
        f"files={len(changed_files)} | proposals={len(new_prop_records)}"
    )


if __name__ == "__main__":
    main()
