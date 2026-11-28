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

import ai_quality_tracker
import free_ai_router
import prompt_adapter

from core_utils import atomic_write_json, load_json_safe
from opencode_review_utils import (
    commit_touched_files,
    extract_python_imports as _extract_python_imports,
    extract_report_json,
    format_commits_diff_context,
    format_pr_diff_context,
    is_code_file,
    normalize_review_report,
)
from state_paths import state_path

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

STATE_FILE = state_path("opencode_review_state.json")
PROPOSALS_FILE = state_path("opencode_review_proposals.json")
REPORT_FILE = ".opencode_review_report.json"

REVIEW_MODE = os.environ.get("REVIEW_MODE", "all").strip().lower() or "all"
PR_NUMBER = os.environ.get("PR_NUMBER", "").strip()
PR_HEAD_REF = os.environ.get("PR_HEAD_REF", "").strip()
PR_BASE_REF = os.environ.get("PR_BASE_REF", "main").strip() or "main"
PROPOSAL_ID = os.environ.get("PROPOSAL_ID", "").strip()
SELECTED_OPTION = os.environ.get("SELECTED_OPTION", "").strip()
CUSTOM_INSTRUCTION = os.environ.get("CUSTOM_INSTRUCTION", "").strip()
NOTIFY_IF_EMPTY = os.environ.get("NOTIFY_IF_EMPTY", "0").strip().lower() in ("1", "true", "yes")
AUTO_MERGE_PR = os.environ.get("AUTO_MERGE_PR", "1").strip().lower() not in ("0", "false", "no")
AUTO_APPLY_RECOMMENDED = os.environ.get("AUTO_APPLY_RECOMMENDED", "1").strip().lower() not in ("0", "false", "no")
try:
    MAX_AUTO_APPLY_PROPOSALS = max(1, int(os.environ.get("MAX_AUTO_APPLY_PROPOSALS", "3")))
except (TypeError, ValueError):
    MAX_AUTO_APPLY_PROPOSALS = 3
OPENCODE_TIMEOUT_SEC = int(os.environ.get("OPENCODE_TIMEOUT_SEC", "240"))

FALLBACK_FREE_MODELS = [
    "opencode/deepseek-v4.1-flash-free",
    "opencode/glm-5.3-flash-free",
    "opencode/big-pickle",
    "opencode/flint-40b-free",
    "opencode/beam-free",
]

SKIP_COMMIT_MARKERS = ("[opencode-review]", "[opencode-pr-review]", "[skip ci]", "[ci skip]")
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


def get_head_subject() -> str:
    return _git_output(["log", "-1", "--format=%s"])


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
    touched_files = commit_touched_files(commits)

    oldest_sha = commits[-1]["sha"]
    parent_ref = f"{oldest_sha}^"
    has_parent = bool(_git_output(["rev-parse", "--verify", parent_ref]))
    diff_cmd = ["diff", f"{parent_ref}..HEAD", "--"] + touched_files[:30] if has_parent else ["show", "--stat"] + [c["sha"] for c in commits[:10]]
    diff_txt = _git_output(diff_cmd)
    return format_commits_diff_context(commits, diff_txt, max_chars=max_chars)


def build_pr_diff_context(base_ref: str = "main", pr_number: str = "", max_chars: int = 24000) -> tuple[str, list[str]]:
    """Costruisce il contesto diff della Pull Request confrontando origin/<base_ref>...HEAD."""
    target_base = f"origin/{base_ref}"
    if not _git_output(["rev-parse", "--verify", target_base]):
        target_base = base_ref

    files_raw = _git_output(["diff", "--name-only", f"{target_base}...HEAD"])
    all_files = [f.strip() for f in files_raw.splitlines() if f.strip()]
    code_files = [f for f in all_files if is_code_file(f)]
    if not code_files:
        return "", []

    commits_raw = _git_output(["log", f"{target_base}..HEAD", "--oneline", "-n20"])
    diff_txt = _git_output(["diff", f"{target_base}...HEAD", "--"] + code_files[:30])
    context = format_pr_diff_context(
        pr_number=pr_number,
        base_ref=base_ref,
        code_files=code_files,
        commits_raw=commits_raw,
        diff_txt=diff_txt,
        max_chars=max_chars,
    )
    return context, code_files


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
    if os.environ.get("TESTING") == "1" or not os.environ.get("OPENROUTER_API_KEY", "").strip():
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
    if not low or "/" not in low or "gemini" in low or low.startswith("google/"):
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
    effective_mode: str = "pr",
    context_chars: int = 0,
    metadata: dict | None = None,
) -> float:
    """Valuta dinamicamente idoneita del modello per coding/review in base a metadati e famiglia."""
    low = model_id.lower()
    score = 50.0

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

    if any(k in low for k in ("vl", "vision", "audio", "tts", "whisper", "embed", "3b", "4b", "7b", "8b")):
        score -= 18.0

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
        explore_bonus = 7.5 if total_runs_all >= 2 else 3.0
        return explore_bonus, "nuovo candidato (esplorazione)"

    runs = int(stats.get("runs") or 0)
    successes = int(stats.get("successes") or 0)
    tests_passed = int(stats.get("tests_passed") or 0)
    avg_dur = float(stats.get("avg_duration_s") or 0.0)

    success_rate = (successes + 1.3) / (runs + 2.0)
    test_rate = (tests_passed + 1.3) / (runs + 2.0)
    perf_delta = ((success_rate - 0.65) * 35.0) + ((test_rate - 0.65) * 20.0)

    if avg_dur > 0:
        if avg_dur < 60:
            perf_delta += 4.0
        elif avg_dur > 240:
            perf_delta -= 6.0

    ucb_bonus = min(6.0, 2.5 * math.sqrt(math.log(max(2, total_runs_all + 1)) / runs))
    perf_delta += ucb_bonus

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
    """Meta-selector AI opzionale a runtime (usa ai_config.LITE_MODEL + thinking_budget=0)."""
    api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
    if not api_key or len(ranked_candidates) < 2:
        return [c["model"] for c in ranked_candidates], ""
    if os.environ.get("TESTING") == "1" or os.environ.get("OPENCODE_LLM_ROUTER", "1").strip().lower() in ("0", "false", "no", "off"):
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


def prioritize_provider_models(
    scored_items: list[dict],
    *,
    primary_provider: str = "opencode",
) -> list[dict]:
    """
    Ordina dinamicamente i candidati free dando priorità al provider primario quando sano
    (es. `opencode` per code review), mantenendo l'altro provider subito dietro come fallback.
    Eventuali modelli in cooldown recente da errore scivolano in coda.
    """
    def _tier(item: dict) -> tuple[int, float, int]:
        mid = str(item.get("model") or "")
        prov = mid.split("/", 1)[0].lower() if "/" in mid else "other"
        in_cooldown = "cooldown" in str(item.get("history_note") or "").lower()
        is_primary = (prov == primary_provider.lower())
        if is_primary and not in_cooldown:
            bucket = 0
        elif (not is_primary) and not in_cooldown:
            bucket = 1
        elif is_primary:
            bucket = 2
        else:
            bucket = 3
        return (bucket, -float(item.get("score") or 0.0), -int(item.get("context_length") or 0))

    return sorted(scored_items, key=_tier)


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
    """Genera una mappa compatta dei principali file Python del repo (nome + righe)."""
    entries = []
    for path in list(Path(".").glob("*.py")) + list(Path("vercel_bot/api").glob("*.py")):
        if not path.is_file():
            continue
        try:
            with path.open("r", encoding="utf-8", errors="ignore") as fh:
                n_lines = sum(1 for _ in fh)
        except OSError:
            n_lines = 0
        entries.append((n_lines, path.as_posix()))
    entries.sort(reverse=True)
    lines = [f"- {fp} ({nl} righe)" for nl, fp in entries[:max_files]]
    return "\n".join(lines)


_STRUCT_IGNORED_DIRS = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    "output",
    "yt_audit_previews",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}
_STRAY_SUFFIXES = (".bak", ".tmp", ".old", ".orig", ".swp", ".pyc")


def _iter_repo_files(root: Path):
    """Itera i file del repo potando le directory ignorate (evita di scansionare .git/node_modules)."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _STRUCT_IGNORED_DIRS)
        for fname in sorted(filenames):
            yield Path(dirpath) / fname


def analyze_repo_structure(root_dir: str | Path = ".") -> dict:
    """
    Analisi strutturale statica del repository (0 token AI):
    individua entrypoint protetti (workflow/Vercel), file orfani, candidati ad accorpamento,
    moduli troppo grandi, gruppi per prefisso di dominio e file residui/vuoti.
    """
    root = Path(root_dir)
    py_files: list[Path] = []
    stray_files: list[str] = []
    workflow_texts: list[str] = []
    root_json_count = 0

    for path in _iter_repo_files(root):
        rel_parts = path.relative_to(root).parts
        if any(part in _STRUCT_IGNORED_DIRS for part in rel_parts):
            continue
        if not path.is_file():
            continue

        rel_posix = path.relative_to(root).as_posix()
        low_name = path.name.lower()

        if len(rel_parts) == 1 and low_name.endswith(".json"):
            root_json_count += 1

        if (
            rel_posix.startswith(".github/workflows/") and low_name.endswith((".yml", ".yaml"))
        ) or rel_posix in ("vercel.json", "opencode.json") or rel_posix.startswith("scripts/"):
            try:
                workflow_texts.append(path.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                pass

        if low_name.endswith(_STRAY_SUFFIXES):
            stray_files.append(rel_posix)
        else:
            try:
                if path.stat().st_size == 0 and path.name not in ("__init__.py", ".gitkeep"):
                    stray_files.append(f"{rel_posix} (vuoto)")
            except OSError:
                pass

        if low_name.endswith(".py"):
            py_files.append(path)

    joined_refs = "\n".join(workflow_texts)

    # Mappa import per ogni file Python
    file_imports: dict[str, set[str]] = {}
    line_counts: dict[str, int] = {}
    for p in py_files:
        rel = p.relative_to(root).as_posix()
        file_imports[rel] = _extract_python_imports(p)
        try:
            with p.open("r", encoding="utf-8", errors="ignore") as fh:
                line_counts[rel] = sum(1 for _ in fh)
        except OSError:
            line_counts[rel] = 0

    non_test_py = [p for p in py_files if not p.relative_to(root).as_posix().startswith("tests/")]
    test_py = [p for p in py_files if p.relative_to(root).as_posix().startswith("tests/")]

    protected_entrypoints: list[str] = []
    orphan_candidates: list[dict] = []
    merge_candidates: list[dict] = []
    large_modules: list[dict] = []
    domain_groups: dict[str, list[str]] = {}

    for p in non_test_py:
        rel = p.relative_to(root).as_posix()
        stem = p.stem
        if stem == "__init__":
            continue

        # Chi importa questo modulo (escludendo se stesso)
        importers = [
            src
            for src, imps in file_imports.items()
            if src != rel and (stem in imps or rel[:-3].replace("/", ".") in imps)
        ]
        non_test_importers = [src for src in importers if not src.startswith("tests/")]

        # Riferimenti in workflow GitHub Actions, vercel.json o scripts/
        is_wf_ref = (
            (p.name in joined_refs)
            or (rel in joined_refs)
            or (rel.startswith("vercel_bot/api/") and f"api/{stem}" in joined_refs)
        )
        if is_wf_ref or rel.startswith("vercel_bot/api/"):
            protected_entrypoints.append(rel)

        n_lines = line_counts.get(rel, 0)
        if n_lines >= 450:
            large_modules.append({"file": rel, "lines": n_lines, "importers": len(non_test_importers)})

        if not non_test_importers and not is_wf_ref and not rel.startswith("vercel_bot/api/"):
            orphan_candidates.append({
                "file": rel,
                "lines": n_lines,
                "only_in_tests": bool(importers),
            })
        elif n_lines <= 80 and len(non_test_importers) <= 1 and not is_wf_ref:
            merge_candidates.append({
                "file": rel,
                "lines": n_lines,
                "used_by": non_test_importers,
            })

        # Raggruppa file root per prefisso di dominio (es. yt_*, pr_*, optimize_*)
        if "/" not in rel and "_" in stem:
            prefix = stem.split("_", 1)[0]
            if len(prefix) >= 2:
                domain_groups.setdefault(prefix, []).append(rel)

    grouped_domains = {k: v for k, v in sorted(domain_groups.items()) if len(v) >= 2}
    large_modules.sort(key=lambda x: x["lines"], reverse=True)
    orphan_candidates.sort(key=lambda x: x["file"])
    merge_candidates.sort(key=lambda x: x["lines"])

    return {
        "root_py_count": sum(1 for p in non_test_py if "/" not in p.relative_to(root).as_posix()),
        "total_py_count": len(non_test_py),
        "test_py_count": len(test_py),
        "root_json_count": root_json_count,
        "protected_entrypoints": sorted(set(protected_entrypoints)),
        "orphan_candidates": orphan_candidates,
        "merge_candidates": merge_candidates,
        "large_modules": large_modules,
        "domain_groups": grouped_domains,
        "stray_files": sorted(set(stray_files)),
    }


def build_repo_structure_report(root_dir: str | Path = ".", max_items: int = 12) -> str:
    """Formatta l'analisi strutturale statica in un blocco compatto pronto per il prompt di code review."""
    st = analyze_repo_structure(root_dir)
    lines = [
        "DIAGNOSTICA STRUTTURA REPOSITORY (calcolata via AST & workflow scan):",
        f"- Moduli Python: {st['total_py_count']} totali ({st['root_py_count']} in root) | Test: {st['test_py_count']} | JSON in root: {st['root_json_count']}",
    ]
    if st["protected_entrypoints"]:
        lines.append(
            f"- Entrypoint protetti (workflow/Vercel, NON rimuovere senza aggiornare i riferimenti): "
            f"{', '.join(st['protected_entrypoints'][:20])}"
        )
    if st["orphan_candidates"]:
        orph = [
            f"{o['file']} ({o['lines']} righe{', solo test' if o['only_in_tests'] else ', 0 riferimenti'})"
            for o in st["orphan_candidates"][:max_items]
        ]
        lines.append("- Candidati orfani/inutilizzati (verifica se eliminabili): " + "; ".join(orph))
    else:
        lines.append("- Candidati orfani/inutilizzati: nessuno rilevato.")

    if st["merge_candidates"]:
        merg = [
            f"{m['file']} ({m['lines']} righe -> usato da {', '.join(m['used_by']) or 'nessuno'})"
            for m in st["merge_candidates"][:max_items]
        ]
        lines.append("- Micro-moduli candidati ad accorpamento: " + "; ".join(merg))

    if st["large_modules"]:
        big = [f"{b['file']} ({b['lines']} righe)" for b in st["large_modules"][:8]]
        lines.append("- Moduli più grandi (>=450 righe, valuta semplificazione): " + ", ".join(big))

    if st["domain_groups"]:
        grp = [f"{k}_* ({len(v)}: {', '.join(v[:5])})" for k, v in list(st["domain_groups"].items())[:8]]
        lines.append("- Gruppi file in root per dominio (valuta accorpamento o package dedicato): " + "; ".join(grp))

    if st["stray_files"]:
        lines.append("- File temporanei/vuoti rilevati: " + ", ".join(st["stray_files"][:max_items]))

    return "\n".join(lines)



def select_best_models_runtime(
    available_models: list[str] | None = None,
    *,
    effective_mode: str = "pr",
    context_chars: int = 0,
    context_summary: str = "",
    state: dict | None = None,
    openrouter_meta: dict[str, dict] | None = None,
    use_llm_router: bool = False,
    now_utc: datetime | None = None,
) -> tuple[list[str], str]:
    """
    Scelta dinamica a runtime del miglior modello gratuito per Code Review:
      - Discovery live (opencode models + catalogo OpenRouter :free)
      - Scoring dinamico per task/contesto + storico performance + cooldown errori
      - Priorità ai modelli OpenCode Free sani, con OpenRouter Free come fallback
    """
    explicit = os.environ.get("OPENCODE_MODEL", "").strip()
    has_openrouter = bool(os.environ.get("OPENROUTER_API_KEY", "").strip())
    or_meta = openrouter_meta if openrouter_meta is not None else (fetch_openrouter_free_metadata() if has_openrouter else {})

    raw_pool: list[str] = []
    for m in (available_models or []):
        if is_free_model_id(m, has_openrouter=has_openrouter) and m not in raw_pool:
            raw_pool.append(m)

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
        prov_tag = 'opencode_free' if m.startswith('opencode/') else 'openrouter_free'
        q_delta = ai_quality_tracker.get_model_quality_adjustment(prov_tag, m, 'code_review')
        total_score = round(cap_score + hist_delta + q_delta, 2)
        scored.append({
            "model": m,
            "score": total_score,
            "context_length": int(meta.get("context_length") or 0),
            "history_note": hist_note,
        })

    # Per code review: priorità ai migliori modelli OpenCode Free sani, OpenRouter Free come fallback
    prioritized = prioritize_provider_models(scored, primary_provider="opencode")
    ordered = [c["model"] for c in prioritized]
    reason = ""

    if explicit:
        ordered = [explicit] + [m for m in ordered if m != explicit]
        reason = "override manuale OPENCODE_MODEL"
    elif prioritized:
        top = prioritized[0]
        prov_lbl = "priorità OpenCode free" if top["model"].startswith("opencode/") else "fallback OpenRouter free"
        reason = f"{prov_lbl} | score {top['score']} ({top['history_note']})"

    return ordered[:10], reason



def select_free_review_models(available_models: list[str] | None = None) -> list[str]:
    """Wrapper retrocompatibile per i test."""
    models, _ = select_best_models_runtime(
        available_models,
        effective_mode="pr",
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
    """Aggiorna le statistiche storiche del modello in opencode_review_state.json."""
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

    _m_str = str(model_id or '')
    if _m_str.startswith(('google/', 'gemini-api/', 'gemini/')):
        _prov = 'gemini'
    elif _m_str.startswith('opencode-go/'):
        _prov = 'opencode_go'
    elif _m_str in _get_opencode_cheap_code_fallback_models():
        _prov = 'opencode_cheap'
    elif _m_str.startswith('opencode/'):
        _prov = 'opencode_free'
    else:
        _prov = 'openrouter_free'
    _prof = prompt_adapter.detect_model_profile(_m_str, task_kind='code_review', provider=_prov)['name']
    _q, _iss = ai_quality_tracker.evaluate_code_review_quality(ok=ok, tests_ok=tests_ok, duration_s=duration_s, had_error=bool(error_msg))
    ai_quality_tracker.record_run(
        task_kind='code_review',
        provider=_prov,
        model_id=_m_str,
        prompt_profile=_prof,
        ok=ok and tests_ok,
        quality_score=_q,
        latency_s=duration_s,
        issues=_iss,
    )


def build_review_prompt(
    effective_mode: str,
    *,
    commits_context: str = "",
    pr_context: str = "",
    proposal: dict | None = None,
    selected_option: str = "",
    custom_instruction: str = "",
) -> str:
    """Costruisce il prompt operativo per OpenCode con verifica codice + struttura file e report JSON strutturato."""
    report_schema_instructions = f"""
AL TERMINE DEL LAVORO, SCRIVI OBBLIGATORIAMENTE IL FILE `{REPORT_FILE}` CON QUESTO SCHEMA JSON ESATTO (valido UTF-8, zero markdown):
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
- NON toccare né eliminare mai i file di stato runtime JSON (history.json, seen_comments.json, pending_comment_replies.json, yt_audit_proposals.json, pending_emails.json, ai_usage_log.json, ai_quality_history.json, opencode_review_state.json, opencode_review_proposals.json, prompts.json).
- NON eliminare né rinominare entrypoint richiamati da `.github/workflows/*.yml` o `vercel_bot/api/` senza aggiornare tutti i riferimenti (per riorganizzazioni grandi usa `decision_proposals`).
- Esegui `TESTING=1 OPENCODE_LLM_ROUTER=0 python3 -m unittest discover -s tests` prima di concludere e assicurati che TUTTI i test passino al 100%.
- Applica direttamente SOLO bug fix sicuri, rimozioni di file realmente morti/inutilizzati (0 riferimenti), accorpamenti di micro-helper ridondanti (aggiornando import e test) e miglioramenti ai test.
- MODALITÀ AUTONOMA ATTIVA (non attendere OK manuale): applica DIRETTAMENTE le migliorie e l'opzione consigliata (con relativi test unitari verdi). Se inserisci comunque voci in `decision_proposals`, imposta sempre `recommended` sull'opzione migliore: l'orchestratore la applicherà automaticamente sul branch della PR senza attendere conferme.
"""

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

    inventory = build_repo_python_inventory(max_files=28)
    structure_diag = build_repo_structure_report()
    extra_ctx = f"\n\n{commits_context}\n" if commits_context else ""
    return (
        "Sei un Senior Staff Python & Software Architect Code Reviewer. Esegui una CODE REVIEW ANALITICA E STRUTTURALE "
        "del repository `MusicCreation`.\n"
        "Le modifiche verranno aperte su un branch dedicato con Pull Request, revisionate e poi mergiate su `main`.\n\n"
        f"{structure_diag}\n\n"
        "MAPPA FILE PYTHON PRINCIPALI:\n"
        f"{inventory}{extra_ctx}\n\n"
        "Obiettivi (rispetta il budget di tempo ~2-3 minuti):\n"
        "1. VERIFICA DETTAGLIATA STRUTTURA FILE: usa la diagnostica sopra per valutare se la struttura del repository può essere semplificata:\n"
        "   - Elimina direttamente solo file davvero orfani/morti/temporanei verificati con 0 riferimenti in codice, test, workflow e Vercel.\n"
        "   - Accorpa direttamente piccoli helper duplicati o micro-moduli inutilmente frammentati se sicuro e non-breaking, aggiornando tutti gli import e i test.\n"
        "   - Per ristrutturazioni più ampie (es. creare sottopackage, spostare molti file root, unificare moduli di dominio o cambiare entrypoint di workflow), NON forzare spostamenti rischiosi: descrivi il piano con opzioni A/B/C in `decision_proposals` e riassumi le osservazioni in `structure_findings`.\n"
        "2. QUALITÀ CODICE & BUG FIX: NON leggere file JSON di dati/log o cartelle output/previews; ispeziona i 5-7 moduli Python più critici e applica 2-4 bug fix reali o ottimizzazioni sicure.\n"
        "3. TEST UNITARI: aggiorna o aggiungi i test per i fix e le semplificazioni applicate, poi esegui `TESTING=1 OPENCODE_LLM_ROUTER=0 python3 -m unittest discover -s tests`.\n"
        f"4. Scrivi subito `{REPORT_FILE}` (compilando anche `structure_findings`) non appena i test sono verdi.\n"
        + report_schema_instructions
    )



def _get_opencode_go_code_fallback_models() -> list[str]:
    return [
        f"opencode-go/{m}" for m in free_ai_router.OPENCODE_GO_FALLBACK_MODELS
        if m != "deepseek-v4-pro"
    ]


def _get_opencode_cheap_code_fallback_models() -> list[str]:
    return [
        f"opencode/{m}" for m in free_ai_router.OPENCODE_CHEAP_PAID_MODELS
        if m != "minimax-m3"
    ]


GEMINI_CODE_FALLBACK_MODELS = [
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-3.5-flash-lite",
]


def _get_opencode_paid_code_fallback_models() -> list[str]:
    """Modelli OpenCode Go (abbonamento) e poi OpenCode economici dopo i modelli free."""
    oc_key = os.environ.get("OPENCODE_API_KEY", "").strip()
    if not oc_key or oc_key == "test-key-no-ai-calls":
        return []
    out: list[str] = []
    if os.environ.get("OPENCODE_USE_GO", "1").strip().lower() not in ("0", "false", "no", "off"):
        out.extend(_get_opencode_go_code_fallback_models())
    if os.environ.get("OPENCODE_ALLOW_CHEAP_PAID", "1").strip().lower() not in ("0", "false", "no", "off"):
        out.extend(_get_opencode_cheap_code_fallback_models())
    return out


def _get_gemini_code_fallback_models() -> list[str]:
    """Ritorna i modelli per l'API diretta Gemini (mai passati alla CLI OpenCode)."""
    gkey = (os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY") or "").strip()
    if not gkey or gkey == "test-key-no-ai-calls":
        return []
    override = os.environ.get("OPENCODE_GEMINI_FALLBACK_MODEL", "").strip()
    if override:
        clean = override.split("/", 1)[-1]
        return [clean] + [m for m in GEMINI_CODE_FALLBACK_MODELS if m != clean]
    return list(GEMINI_CODE_FALLBACK_MODELS)


def _call_gemini_direct_api(
    prompt: str,
    *,
    effective_mode: str = "pr",
    state: dict | None = None,
    timeout: int = 90,
) -> tuple[bool, str, str, float]:
    """Fallback finale: chiama direttamente l'API REST Gemini v1beta senza passare da OpenCode."""
    import urllib.error
    import urllib.request

    api_key = (os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key or api_key == "test-key-no-ai-calls":
        return False, "", "GOOGLE_API_KEY non disponibile per fallback diretto Gemini", 0.0

    last_err = ""
    for raw_model in _get_gemini_code_fallback_models():
        model_id = raw_model.split("/", 1)[-1]
        try:
            adapted_prompt, prof_name = prompt_adapter.adapt_opencode_agent_prompt(
                f"google/{model_id}", prompt, effective_mode=effective_mode
            )
        except Exception:
            adapted_prompt, prof_name = prompt, "gemini_native"

        direct_prompt = (
            f"{adapted_prompt}\n\n"
            "MODALITA API DIRETTA GEMINI (senza shell locale): non puoi scrivere file su disco.\n"
            f"Restituisci ESCLUSIVAMENTE l'oggetto JSON valido previsto per `{REPORT_FILE}` "
            "(senza testo extra ne markdown)."
        )
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_id}:generateContent"
        )
        payload = {
            "contents": [{"parts": [{"text": direct_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
            method="POST",
        )
        print(f"✨ [Gemini Direct API] Fallback diretto su {model_id} [profilo: {prof_name}]")
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            dur = round(time.monotonic() - t0, 1)
            parts = (
                (data.get("candidates") or [{}])[0]
                .get("content", {})
                .get("parts", [])
            )
            text = "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
            if not text:
                dur = round(time.monotonic() - t0, 1)
                last_err = f"risposta vuota da Gemini API ({model_id})"
                print(f"⚠️ [Gemini Direct API] {last_err}")
                if state is not None:
                    record_model_outcome(
                        state, f"gemini-api/{model_id}", ok=False, tests_ok=False, duration_s=dur, error_msg=last_err
                    )
                continue
            cleaned = text
            if "```" in cleaned:
                chunks = cleaned.split("```")
                if len(chunks) >= 3:
                    cleaned = chunks[1].removeprefix("json").strip()
            if not cleaned.startswith("{") and "{" in cleaned and "}" in cleaned:
                cleaned = cleaned[cleaned.find("{") : cleaned.rfind("}") + 1]
            parsed = json.loads(cleaned)
            if not isinstance(parsed, dict):
                raise ValueError("JSON Gemini non è un oggetto")
            Path(REPORT_FILE).write_text(
                json.dumps(parsed, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            return True, f"gemini-api/{model_id}", text, dur
        except urllib.error.HTTPError as exc:
            dur = round(time.monotonic() - t0, 1)
            body = exc.read().decode("utf-8", errors="replace")[:200]
            last_err = f"Gemini API HTTP {exc.code} su {model_id}: {body}"
            print(f"⚠️ [Gemini Direct API] {last_err[:180]}")
            if state is not None:
                record_model_outcome(
                    state, f"gemini-api/{model_id}", ok=False, tests_ok=False, duration_s=dur, error_msg=last_err
                )
        except Exception as exc:
            dur = round(time.monotonic() - t0, 1)
            last_err = f"Gemini API errore su {model_id}: {str(exc)[:220]}"
            print(f"⚠️ [Gemini Direct API] {last_err[:180]}")
            if state is not None:
                record_model_outcome(
                    state, f"gemini-api/{model_id}", ok=False, tests_ok=False, duration_s=dur, error_msg=last_err
                )

    return False, "", last_err or "Fallback diretto Gemini fallito", 0.0


def run_opencode_with_fallback(
    prompt: str,
    models: list[str],
    opencode_bin: str,
    *,
    state: dict | None = None,
    effective_mode: str = "pr",
    allow_gemini_fallback: bool = True,
) -> tuple[bool, str, str, float]:
    """
    Esegue `opencode run -m <model>` adattando a runtime il prompt a ciascun modello:
      1) OpenCode Free e OpenRouter Free
      2) OpenCode Go (incluso nell'abbonamento) e OpenCode economico (se abilitati)
    Gemini non viene mai passato alla CLI OpenCode: se tutti i modelli precedenti falliscono,
    viene usata direttamente l'API REST Gemini come ultimo fallback.
    """
    env = os.environ.copy()
    env.setdefault("OPENCODE_PERMISSION", '{"*":"allow"}')
    env.pop("GEMINI_API_KEY", None)
    env.pop("GOOGLE_GENERATIVE_AI_API_KEY", None)

    candidate_chain = [
        m
        for m in (models or [])
        if "gemini" not in str(m).lower() and not str(m).lower().startswith("google/")
    ]
    if (
        os.environ.get("TESTING", "").strip() != "1"
        or os.environ.get("OPENCODE_ALLOW_PAID_FALLBACK_IN_TEST") == "1"
    ):
        for om in _get_opencode_paid_code_fallback_models():
            if om not in candidate_chain and "gemini" not in om.lower():
                candidate_chain.append(om)

    last_err = ""
    paid_cheap = set(_get_opencode_cheap_code_fallback_models())
    for model in candidate_chain:
        adapted_prompt, prof_name = prompt_adapter.adapt_opencode_agent_prompt(
            model, prompt, effective_mode=effective_mode
        )
        tier_lbl = (
            "fallback Gemini"
            if model.startswith("google/")
            else "OpenCode Go"
            if model.startswith("opencode-go/")
            else "economico OpenCode"
            if model in paid_cheap
            else "free"
        )
        print(f"🤖 [OpenCode] Avvio modello ({tier_lbl}): {model} [profilo prompt: {prof_name}]")
        if os.path.exists(REPORT_FILE):
            try:
                os.remove(REPORT_FILE)
            except OSError:
                pass
        t0 = time.monotonic()
        try:
            proc = _run_cmd(
                [opencode_bin, "run", "-m", model, adapted_prompt],
                timeout=OPENCODE_TIMEOUT_SEC,
                env=env,
            )
            dur = round(time.monotonic() - t0, 1)
            if proc.returncode == 0 and (os.path.exists(REPORT_FILE) or (proc.stdout or "").strip()):
                return True, model, (proc.stdout or ""), dur
            last_err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:350]
            print(f"⚠️ [OpenCode] Modello {model} non riuscito ({dur}s): {last_err[:180]}")
            if state is not None:
                record_model_outcome(state, model, ok=False, tests_ok=False, duration_s=dur, error_msg=last_err)
        except subprocess.TimeoutExpired:
            dur = round(time.monotonic() - t0, 1)
            last_err = f"timeout dopo {OPENCODE_TIMEOUT_SEC}s su {model}"
            print(f"⚠️ [OpenCode] {last_err}")
            if state is not None:
                record_model_outcome(state, model, ok=False, tests_ok=False, duration_s=dur, error_msg=last_err)
        except Exception as exc:
            dur = round(time.monotonic() - t0, 1)
            last_err = str(exc)[:300]
            print(f"⚠️ [OpenCode] Eccezione su {model}: {last_err}")
            if state is not None:
                record_model_outcome(state, model, ok=False, tests_ok=False, duration_s=dur, error_msg=last_err)

    if allow_gemini_fallback and (
        os.environ.get("TESTING", "").strip() != "1"
        or os.environ.get("OPENCODE_ALLOW_GEMINI_FALLBACK_IN_TEST") == "1"
    ):
        ok_gem, used_gem, out_gem, dur_gem = _call_gemini_direct_api(
            prompt, effective_mode=effective_mode, state=state
        )
        if ok_gem:
            return True, used_gem, out_gem, dur_gem
        if out_gem and not last_err:
            last_err = out_gem

    return False, "", last_err, 0.0



def parse_review_report(stdout_text: str = "") -> dict:
    """Legge .opencode_review_report.json o estrae un blocco JSON da stdout come fallback."""
    raw_data = None
    if os.path.exists(REPORT_FILE):
        try:
            raw_data = json.loads(Path(REPORT_FILE).read_text(encoding="utf-8"))
        except Exception:
            raw_data = None

    if raw_data is None:
        raw_data = extract_report_json(stdout_text)
    return normalize_review_report(raw_data)


def run_unit_tests_gate() -> tuple[bool, str]:
    """Esegue l'intera suite unit test del repo in ambiente privo di chiavi AI reali (zero token)."""
    safe_env = os.environ.copy()
    safe_env["TESTING"] = "1"
    safe_env["OPENCODE_LLM_ROUTER"] = "0"
    safe_env["GOOGLE_API_KEY"] = "test-key-no-ai-calls"
    safe_env["GEMINI_API_KEY"] = ""
    safe_env["OPENROUTER_API_KEY"] = ""
    safe_env["OPENCODE_API_KEY"] = ""
    proc = _run_cmd(["python3", "-m", "unittest", "discover", "-s", "tests"], timeout=180, env=safe_env)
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


def _ensure_git_identity() -> None:
    if not _git_output(["config", "user.name"]):
        _run_cmd(["git", "config", "user.name", "github-actions[bot]"], timeout=15)
    if not _git_output(["config", "user.email"]):
        _run_cmd(["git", "config", "user.email", "github-actions[bot]@users.noreply.github.com"], timeout=15)


def _cleanup_report_file() -> None:
    if os.path.exists(REPORT_FILE):
        try:
            os.remove(REPORT_FILE)
        except OSError:
            pass


def create_branch_and_pull_request(
    mode: str,
    title: str,
    body: str,
    base_branch: str = "main",
) -> tuple[bool, str, str, str]:
    """
    Crea un branch dedicato `opencode/<mode>-<ts>`, committa le modifiche, pusha e apre una PR verso `main`.
    Ritorna: (ok, branch_name, pr_number, pr_url_or_err).
    """
    _ensure_git_identity()
    _cleanup_report_file()
    slug = re.sub(r"[^a-z0-9]+", "-", str(mode or "audit").lower()).strip("-") or "audit"
    branch_name = f"opencode/{slug}-{int(time.time())}"

    c_proc = _run_cmd(["git", "checkout", "-b", branch_name], timeout=30)
    if c_proc.returncode != 0:
        return False, "", "", f"git checkout -b fallito: {(c_proc.stderr or c_proc.stdout).strip()[:200]}"

    return push_branch_and_create_pull_request(
        branch_name,
        title,
        body,
        base_branch,
        commit_message=f"OpenCode {mode}: {title[:72]} [opencode-review]",
    )


def commit_and_push_pr_updates(pr_branch: str, pr_number: str) -> tuple[bool, str]:
    """Committa e pusha le correzioni applicate da OpenCode direttamente sul branch della PR."""
    _ensure_git_identity()
    _cleanup_report_file()
    _run_cmd(["git", "add", "-A"], timeout=30)
    diff_chk = _run_cmd(["git", "diff", "--staged", "--quiet"], timeout=15)
    if diff_chk.returncode == 0:
        return True, "nessuna modifica aggiuntiva"

    msg = f"OpenCode PR #{pr_number or '?'} review fixes [opencode-pr-review]"
    c_proc = _run_cmd(["git", "commit", "-m", msg], timeout=30)
    if c_proc.returncode != 0:
        return False, (c_proc.stderr or c_proc.stdout).strip()[:240]

    target = pr_branch or "HEAD"
    p_proc = _run_cmd(["git", "push", "origin", target], timeout=60)
    if p_proc.returncode != 0:
        return False, (p_proc.stderr or p_proc.stdout).strip()[:240]
    return True, "push sulla PR completato"


def post_pr_comment(pr_number: str, body: str) -> None:
    if not pr_number:
        return
    _run_cmd(["gh", "pr", "comment", str(pr_number), "--body", body[:3500]], timeout=30)


def get_pr_status(pr_number: str) -> dict:
    """Legge stato, mergeable, mergeStateStatus e statusCheckRollup della PR tramite gh CLI."""
    if not pr_number:
        return {}
    try:
        proc = _run_cmd(
            [
                "gh", "pr", "view", str(pr_number), "--json",
                "state,mergeable,mergeStateStatus,headRefName,baseRefName,title,url,statusCheckRollup",
            ],
            timeout=30,
        )
    except Exception:
        return {}
    if proc.returncode != 0:
        return {}
    try:
        data = json.loads(proc.stdout or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}



def _inspect_other_ci_checks(info: dict) -> tuple[bool, list[str]]:
    """
    Controlla gli altri check CI sulla PR (escludendo OpenCode stesso per evitare deadlock).
    Ritorna: (ci_pending, failed_names).
    """
    pending = False
    failed: list[str] = []
    for chk in info.get("statusCheckRollup") or []:
        if not isinstance(chk, dict):
            continue
        name = str(chk.get("name") or chk.get("context") or "").strip()
        if "opencode" in name.lower():
            continue
        status = str(chk.get("status") or chk.get("state") or "").upper()
        concl = str(chk.get("conclusion") or "").upper()
        if status in ("QUEUED", "IN_PROGRESS", "PENDING", "WAITING", "REQUESTED"):
            pending = True
        elif concl in ("FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE") or status in ("FAILURE", "ERROR"):
            failed.append(name or "CI")
    return pending, failed


def approve_pull_request(pr_number: str, summary: str = "") -> tuple[bool, str]:
    """
    Approva formalmente la Pull Request tramite `gh pr review --approve`.
    Gestisce in modo trasparente il limite GitHub che impedisce a un bot di auto-approvare PR da lui stesso create.
    """
    if not pr_number:
        return False, "numero PR mancante"
    body = f"✅ Approvata automaticamente da OpenCode Code Review.\n\n{summary[:600]}".strip()
    proc = _run_cmd(["gh", "pr", "review", str(pr_number), "--approve", "--body", body], timeout=45)
    if proc.returncode == 0:
        return True, "PR approvata"
    err = (proc.stderr or proc.stdout or "").strip()
    low = err.lower()
    if "approve your own pull request" in low or "cannot approve your own" in low:
        return True, "PR self-authored (approvazione GitHub non richiesta)"
    return False, err[:220]


def merge_pull_request(pr_number: str, max_wait_s: int = 90, poll_interval_s: int = 10) -> tuple[bool, str]:
    """
    Completa la PR con merge diretto (senza richiedere GitHub Allow auto-merge):
    - verifica PR già mergiata o chiusa
    - se BEHIND rispetto a main esegue gh pr update-branch
    - attende eventuali altri check CI (es. Run Unit Tests) fino a max_wait_s
    - esegue gh pr merge --squash --delete-branch (fallback --merge)
    """
    if not pr_number:
        return False, "numero PR mancante"

    waited = 0
    ci_pending = False
    m_status = ""
    while True:
        info = get_pr_status(pr_number)
        if not info:
            # gh pr view fallito o risposta non valida: non rischiare un merge al buio.
            if waited < max_wait_s:
                step = max(1, min(poll_interval_s, max_wait_s - waited))
                time.sleep(step)
                waited += step
                continue
            return False, "impossibile leggere lo stato della PR"

        state_str = str(info.get("state") or "").upper()
        if state_str == "MERGED":
            return True, "PR già mergiata su main"
        if state_str == "CLOSED":
            return False, "PR già chiusa"

        m_status = str(info.get("mergeStateStatus") or "").upper()
        if m_status == "BEHIND":
            upd = _run_cmd(["gh", "pr", "update-branch", str(pr_number)], timeout=45)
            if upd.returncode == 0 and waited < max_wait_s:
                step = max(1, min(poll_interval_s, 5, max_wait_s - waited))
                time.sleep(step)
                waited += step
                continue

        ci_pending, ci_failed = _inspect_other_ci_checks(info)
        if ci_failed:
            return False, f"check CI falliti: {', '.join(ci_failed[:4])}"
        if (ci_pending or m_status == "UNKNOWN") and waited < max_wait_s:
            step = max(1, min(poll_interval_s, max_wait_s - waited))
            time.sleep(step)
            waited += step
            continue
        break

    # Se dopo l'attesa i check CI sono ancora in corso (o lo stato è ignoto),
    # non tentare il merge: si rischierebbe di mergiare codice non ancora validato.
    if ci_pending:
        return False, f"CI ancora in corso dopo {waited}s: merge rinviato"
    if m_status == "UNKNOWN":
        return False, f"stato merge PR sconosciuto dopo {waited}s: merge rinviato"
    if m_status == "DIRTY":
        return False, "PR in conflitto con la base (DIRTY): merge impossibile"

    last_err = ""
    for extra in (["--squash", "--delete-branch"], ["--merge", "--delete-branch"]):
        proc = _run_cmd(["gh", "pr", "merge", str(pr_number)] + extra, timeout=60)
        if proc.returncode == 0:
            return True, (proc.stdout or "PR mergiata su main").strip()[:200]
        last_err = (proc.stderr or proc.stdout).strip()[:240]
    return False, last_err



def reconcile_stale_opencode_prs(max_age_days: int = 7) -> list[str]:
    """
    Recupera eventuali PR opencode/* rimaste aperte da esecuzioni precedenti:
    - se pronte/aggiornabili le porta a merge
    - se ferme in conflitto da oltre max_age_days le chiude eliminando il branch
    """
    proc = _run_cmd(
        ["gh", "pr", "list", "--state", "open", "--limit", "15", "--json", "number,headRefName,updatedAt,mergeStateStatus"],
        timeout=30,
    )
    if proc.returncode != 0:
        return []
    try:
        prs = json.loads(proc.stdout or "[]")
    except Exception:
        return []

    actions: list[str] = []
    for pr in prs or []:
        if not isinstance(pr, dict):
            continue
        head_ref = str(pr.get("headRefName") or "")
        if not head_ref.startswith("opencode/"):
            continue
        num = str(pr.get("number") or "").strip()
        if not num:
            continue
        m_status = str(pr.get("mergeStateStatus") or "").upper()
        age_h = _hours_since_iso(str(pr.get("updatedAt") or "")) or 0.0

        if m_status in ("CLEAN", "HAS_HOOKS", "BEHIND"):
            ok, msg = merge_pull_request(num)
            if ok:
                actions.append(f"PR #{num} recuperata e mergiata ({msg})")
                continue

        if age_h >= max_age_days * 24.0 and m_status == "DIRTY":
            # Chiude solo PR realmente in conflitto: un merge fallito per motivi
            # transitori (CI lenta, permessi, rate limit) non deve distruggere lavoro.
            c_proc = _run_cmd(
                [
                    "gh", "pr", "close", num, "--delete-branch",
                    "--comment", f"Chiusura automatica: PR OpenCode obsoleta (>{max_age_days}gg, stato={m_status or 'N/D'}).",
                ],
                timeout=30,
            )
            if c_proc.returncode == 0:
                actions.append(f"PR #{num} obsoleta chiusa ({head_ref})")
    return actions



def verify_and_self_heal_tests(used_model: str, free_models: list[str], opencode_bin: str) -> tuple[bool, str, list[str], bool]:
    """Esegue safety gate unit test con 1 pass di auto-riparazione e rollback automatico se persiste."""
    changed_files = get_modified_code_files()
    if not changed_files:
        return True, "Nessuna modifica ai file di codice.", [], False

    tests_ok, test_out = run_unit_tests_gate()
    if not tests_ok:
        print("⚠️ [OpenCode] Test falliti dopo le modifiche: avvio 1 pass di auto-riparazione...")
        heal_prompt = (
            "Le modifiche appena applicate hanno rotto alcuni test unitari. "
            "Correggi subito il codice o i test finché `TESTING=1 OPENCODE_LLM_ROUTER=0 python3 -m unittest discover -s tests` passa al 100%, "
            "senza fare git commit/push.\n\nOUTPUT ERRORE TEST:\n"
            f"```\n{test_out}\n```"
        )
        run_opencode_with_fallback(
            heal_prompt, [used_model] + [m for m in free_models if m != used_model][:2], opencode_bin, effective_mode="self_heal"
        )
        _cleanup_report_file()
        tests_ok, test_out = run_unit_tests_gate()

    if tests_ok:
        return True, f"✅ Suite unit test verde ({len(changed_files)} file aggiornati)", changed_files, False

    rollback_working_tree_code()
    return False, f"⚠️ Modifiche annullate (rollback automatico: test falliti)\n<code>{html.escape(test_out[-240:])}</code>", [], True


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


def resolve_pr_conflicts_if_needed(
    pr_number: str,
    pr_branch: str,
    base_ref: str,
    state: dict,
    opencode_bin: str,
    avail_models: list[str],
) -> tuple[bool, bool, str]:
    """
    Verifica se la PR presenta conflitti di merge (CONFLICTING/DIRTY) e li risolve in autonomia
    tramite `pr_conflict_resolver.resolve_single_pr_conflict` (senza doppio merge).
    Ritorna: (had_conflicts, resolved_ok, detail_msg).
    """
    if not pr_number:
        return False, True, ""
    info = get_pr_status(pr_number)
    mergeable = str(info.get("mergeable") or "").upper()
    m_state = str(info.get("mergeStateStatus") or "").upper()
    if mergeable != "CONFLICTING" and m_state != "DIRTY":
        return False, True, ""

    import pr_conflict_resolver as pcr

    pr_dict = {
        "number": int(pr_number) if str(pr_number).isdigit() else pr_number,
        "title": str(info.get("title") or f"PR #{pr_number}"),
        "headRefName": str(info.get("headRefName") or pr_branch),
        "baseRefName": str(info.get("baseRefName") or base_ref or "main"),
        "url": str(info.get("url") or ""),
    }
    c_res = pcr.resolve_single_pr_conflict(
        pr_dict, state, opencode_bin, avail_models, auto_merge=False
    )
    ok = bool(c_res.get("resolved"))
    detail = str(c_res.get("summary") or c_res.get("error") or "")
    return True, ok, detail


def auto_apply_recommended_proposals(
    decision_proposals: list[dict],
    *,
    used_model: str,
    free_models: list[str],
    opencode_bin: str,
    state: dict,
    commit_each_on_branch: bool = False,
    commit_tag: str = "[opencode-review]",
) -> tuple[list[dict], list[dict], list[str]]:
    """
    Applica automaticamente l'opzione `recommended` di ciascuna proposta generata dalla review
    senza attendere conferme manuali, protetta dal safety gate unittest a 0 token AI.
    Ritorna: (applied_records, failed_records, all_changed_files).
    """
    applied: list[dict] = []
    failed: list[dict] = []
    all_changed: list[str] = []
    now_iso = datetime.now(timezone.utc).isoformat()
    ts = int(time.time())

    for idx, dec in enumerate((decision_proposals or [])[:MAX_AUTO_APPLY_PROPOSALS], start=1):
        opts = dec.get("options") or []
        rec_key = str(dec.get("recommended") or (opts[0].get("key") if opts else "A")).strip().upper()
        rec_opt = next((o for o in opts if str(o.get("key") or "").upper() == rec_key), opts[0] if opts else {})
        prop_rec = {
            "id": f"oc_{ts}_{idx}",
            "status": "pending",
            "created_at": now_iso,
            "mode": "auto_recommended",
            "model_used": used_model,
            "title": str(dec.get("title") or f"Proposta {idx}"),
            "context": str(dec.get("context") or ""),
            "options": opts,
            "recommended": rec_key,
            "selected_option": rec_key,
            "selected_label": str(rec_opt.get("label") or rec_key),
        }
        print(f"⚡ [OpenCode Auto-Apply] Applico proposta consigliata ({rec_key}): {prop_rec['title']}")
        apply_prompt = build_review_prompt("apply", proposal=prop_rec, selected_option=rec_key)
        chain = ([used_model] + [m for m in free_models if m != used_model][:2]) if used_model else list(free_models[:3])
        ok_run, apply_model, _out, dur = run_opencode_with_fallback(
            apply_prompt, chain, opencode_bin, state=state, effective_mode="apply"
        )
        _cleanup_report_file()
        if not ok_run:
            # Isola il fallimento: se i precedenti sono già committati, scarta i residui
            # non committati così non inquinano la proposta successiva.
            if commit_each_on_branch:
                rollback_working_tree_code()
            prop_rec["status"] = "error"
            failed.append(prop_rec)
            continue

        tests_ok, _tnote, changed, rolled_back = verify_and_self_heal_tests(apply_model, free_models, opencode_bin)
        record_model_outcome(
            state,
            apply_model,
            ok=True,
            tests_ok=tests_ok,
            duration_s=dur,
            error_msg="" if tests_ok else "auto-apply recommended tests failed",
        )
        if tests_ok and not rolled_back:
            if commit_each_on_branch and changed:
                _ensure_git_identity()
                _run_cmd(["git", "add", "-A"], timeout=30)
                c_proc = _run_cmd(
                    ["git", "commit", "-m", f"OpenCode auto-apply ({rec_key}): {prop_rec['title'][:64]} {commit_tag}"],
                    timeout=30,
                )
                if c_proc.returncode != 0:
                    rollback_working_tree_code()
                    prop_rec["status"] = "error"
                    failed.append(prop_rec)
                    continue
            prop_rec["status"] = "auto_applied"
            prop_rec["applied_at"] = datetime.now(timezone.utc).isoformat()
            prop_rec["model_used"] = apply_model
            for cf in changed:
                if cf not in all_changed:
                    all_changed.append(cf)
            applied.append(prop_rec)
        else:
            prop_rec["status"] = "error"
            failed.append(prop_rec)

    return applied, failed, all_changed


def push_branch_and_create_pull_request(
    branch_name: str,
    title: str,
    body: str,
    base_branch: str = "main",
    *,
    commit_message: str = "",
) -> tuple[bool, str, str, str]:
    """Pusha un branch dedicato già creato/committato e apre la Pull Request verso `base_branch`."""
    _ensure_git_identity()
    _cleanup_report_file()
    _run_cmd(["git", "add", "-A"], timeout=30)
    if _run_cmd(["git", "diff", "--staged", "--quiet"], timeout=15).returncode != 0:
        msg = commit_message or f"OpenCode update: {title[:72]} [opencode-review]"
        c_proc = _run_cmd(["git", "commit", "-m", msg], timeout=30)
        if c_proc.returncode != 0:
            return False, branch_name, "", f"git commit fallito: {(c_proc.stderr or c_proc.stdout).strip()[:200]}"

    push_proc = _run_cmd(["git", "push", "-u", "origin", branch_name], timeout=60)
    if push_proc.returncode != 0:
        return False, branch_name, "", f"git push branch fallito: {(push_proc.stderr or push_proc.stdout).strip()[:200]}"

    pr_proc = _run_cmd(
        ["gh", "pr", "create", "--base", base_branch, "--head", branch_name, "--title", title[:120], "--body", body[:4000]],
        timeout=60,
    )
    if pr_proc.returncode != 0:
        return False, branch_name, "", f"gh pr create fallito: {(pr_proc.stderr or pr_proc.stdout).strip()[:260]}"

    pr_url = (pr_proc.stdout or "").strip().splitlines()[-1].strip()
    m = re.search(r"/pull/(\d+)", pr_url)
    pr_num = m.group(1) if m else ""
    return True, branch_name, pr_num, pr_url


def run_pr_review_cycle(
    pr_number: str,
    pr_branch: str,
    base_ref: str,
    state: dict,
    opencode_bin: str,
    avail_models: list[str],
    *,
    skip_if_already_reviewed: bool = True,
) -> dict:
    """
    Ciclo autonomo completo su una Pull Request (zero attese OK):
    1) Se la PR ha conflitti con base_ref li risolve subito via pr_conflict_resolver
    2) Analizza il diff PR e applica direttamente fix + proposte consigliate sul branch PR
    3) Verifica i test unitari (0 token AI) con self-heal + rollback
    4) Pusha gli aggiornamenti sulla PR, commenta, approva e completa il merge su main
       (risolvendo eventuali conflitti sopraggiunti prima del merge).
    """
    if skip_if_already_reviewed and "[opencode-pr-review]" in get_head_subject().lower():
        print(f"⏭️ [OpenCode PR #{pr_number}] Ultima commit già generata dalla PR review, salto per evitare loop.")
        return {"skipped": True, "merged": False, "tests_ok": True, "summary": "PR già revisionata."}

    had_conflicts, conflict_ok, conflict_detail = resolve_pr_conflicts_if_needed(
        pr_number, pr_branch, base_ref, state, opencode_bin, avail_models
    )
    if had_conflicts and not conflict_ok:
        return {
            "skipped": False,
            "approved": False,
            "merged": False,
            "tests_ok": False,
            "error": f"Conflitti PR #{pr_number} non risolti: {conflict_detail[:260]}",
            "used_model": "",
            "changed_files": [],
        }

    pr_context, pr_code_files = build_pr_diff_context(base_ref=base_ref, pr_number=pr_number)
    if not pr_code_files:
        print(f"ℹ️ [OpenCode PR #{pr_number}] Nessun file di codice modificato nella PR.")
        if pr_number:
            approve_pull_request(pr_number, "Nessun file di codice modificato: approvazione automatica.")
        merged, merge_msg = (merge_pull_request(pr_number) if AUTO_MERGE_PR and pr_number else (False, "auto-merge disattivo"))
        return {
            "skipped": False,
            "approved": bool(pr_number),
            "merged": merged,
            "merge_msg": merge_msg,
            "tests_ok": True,
            "summary": "PR senza file di codice.",
            "used_model": "",
            "changed_files": [],
        }

    free_models, selection_reason = select_best_models_runtime(
        avail_models,
        effective_mode="pr",
        context_chars=len(pr_context),
        context_summary=f"PR #{pr_number}: {len(pr_code_files)} file ({', '.join(pr_code_files[:6])})",
        state=state,
    )
    print(f"🧠 [OpenCode PR #{pr_number}] Modelli runtime ({selection_reason}): {', '.join(free_models[:6])}")

    prompt = build_review_prompt("pr", pr_context=pr_context)
    ok_run, used_model, stdout_txt, run_dur = run_opencode_with_fallback(
        prompt, free_models, opencode_bin, state=state, effective_mode="pr"
    )
    if not ok_run:
        return {"skipped": False, "approved": False, "merged": False, "tests_ok": False, "error": stdout_txt[:350], "used_model": "", "changed_files": []}

    report = parse_review_report(stdout_txt)
    _cleanup_report_file()

    tests_ok, tests_note, changed_files, rolled_back = verify_and_self_heal_tests(used_model, free_models, opencode_bin)
    record_model_outcome(
        state, used_model, ok=True, tests_ok=tests_ok, duration_s=run_dur, error_msg="" if tests_ok else "PR tests failed"
    )

    push_ok, push_msg = True, "nessuna modifica extra"
    if changed_files and tests_ok:
        push_ok, push_msg = commit_and_push_pr_updates(pr_branch, pr_number)

    # Se sono rimaste decision_proposals nella PR review, applica automaticamente quelle consigliate
    auto_applied_pr: list[dict] = []
    if AUTO_APPLY_RECOMMENDED and tests_ok and push_ok and report.get("decision_proposals"):
        auto_applied_pr, _failed_pr, extra_changed = auto_apply_recommended_proposals(
            report["decision_proposals"],
            used_model=used_model,
            free_models=free_models,
            opencode_bin=opencode_bin,
            state=state,
            commit_each_on_branch=True,
            commit_tag="[opencode-pr-review]",
        )
        if extra_changed:
            for cf in extra_changed:
                if cf not in changed_files:
                    changed_files.append(cf)
            target_ref = pr_branch or "HEAD"
            p_extra = _run_cmd(["git", "push", "origin", target_ref], timeout=60)
            push_ok = p_extra.returncode == 0
            push_msg = "push fix + proposte consigliate completato" if push_ok else (p_extra.stderr or p_extra.stdout).strip()[:200]

    # Verifica comunque i test sulla PR anche se OpenCode non ha fatto modifiche extra
    if not changed_files:
        tests_ok, raw_out = run_unit_tests_gate()
        tests_note = (
            "✅ Suite unit test verde (nessuna modifica aggiuntiva necessaria)"
            if tests_ok
            else f"❌ Test PR falliti:\n<code>{html.escape(raw_out[-240:])}</code>"
        )

    comment_lines = [
        f"### 🤖 OpenCode PR Review (`{used_model}`)",
        f"- **Esito test:** {'✅ Verdi' if tests_ok else '❌ Falliti'}",
        f"- **Riepilogo:** {report['summary_it']}",
    ]
    if had_conflicts:
        comment_lines.append(f"- **Conflitti risolti automaticamente:** {conflict_detail or 'sì'}")
    if report["applied_fixes"] and not rolled_back:
        comment_lines.append("- **Modifiche applicate alla PR:**\n" + "\n".join(f"  - {fx}" for fx in report["applied_fixes"][:8]))
    if auto_applied_pr:
        comment_lines.append(
            "- **Proposte consigliate applicate in automatico:**\n"
            + "\n".join(f"  - {p['title']} ({p['selected_option']}: {p['selected_label']})" for p in auto_applied_pr)
        )
    if changed_files:
        comment_lines.append(f"- **File aggiornati nella PR:** `{', '.join(changed_files[:12])}` ({push_msg})")
    if report.get("structure_findings"):
        comment_lines.append(
            "- **Verifica struttura file:**\n"
            + "\n".join(f"  - {sf}" for sf in report["structure_findings"][:6])
        )
    post_pr_comment(pr_number, "\n".join(comment_lines))

    approved, approve_msg = False, "approvazione saltata"
    merged, merge_msg = False, "merge saltato"
    if pr_number and tests_ok and push_ok:
        approved, approve_msg = approve_pull_request(pr_number, report.get("summary_it", ""))
        if AUTO_MERGE_PR:
            merged, merge_msg = merge_pull_request(pr_number)
            # Se main è avanzato durante la review generando conflitti, li risolve e completa il merge
            if not merged:
                late_conf, late_ok, late_detail = resolve_pr_conflicts_if_needed(
                    pr_number, pr_branch, base_ref, state, opencode_bin, avail_models
                )
                if late_conf and late_ok:
                    approved, approve_msg = approve_pull_request(pr_number, f"Conflitti risolti: {late_detail}")
                    merged, merge_msg = merge_pull_request(pr_number)

    return {
        "skipped": False,
        "approved": approved,
        "approve_msg": approve_msg,
        "merged": merged,
        "merge_msg": merge_msg,
        "tests_ok": tests_ok,
        "tests_note": tests_note,
        "used_model": used_model,
        "selection_reason": selection_reason,
        "changed_files": changed_files,
        "rolled_back": rolled_back,
        "auto_applied_proposals": auto_applied_pr,
        "conflicts_resolved": had_conflicts and conflict_ok,
        "report": report,
        "duration_s": run_dur,
    }



def main():
    state = load_json_safe(STATE_FILE, {})
    if not isinstance(state, dict):
        state = {}
    proposals = load_json_safe(PROPOSALS_FILE, [])
    if not isinstance(proposals, list):
        proposals = []

    opencode_bin = resolve_opencode_bin()
    avail = discover_available_models(opencode_bin)
    has_oc_key = bool(os.environ.get("OPENCODE_API_KEY", "").strip())
    has_or_key = bool(os.environ.get("OPENROUTER_API_KEY", "").strip())
    print(
        f"🔑 [OpenCode] Auth attiva: OPENCODE_API_KEY={'sì' if has_oc_key else 'no'} | "
        f"OPENROUTER_API_KEY={'sì' if has_or_key else 'no'} | scoperti={len(avail)}"
    )

    effective_mode = REVIEW_MODE
    if effective_mode in ("auto", "incremental"):
        effective_mode = "all"

    # =========================================================================
    # RAMO 1: CODE REVIEW AUTONOMA SU PULL REQUEST (risolve conflitti + approva + merge)
    # =========================================================================
    if effective_mode == "pr":
        pr_res = run_pr_review_cycle(
            pr_number=PR_NUMBER,
            pr_branch=PR_HEAD_REF,
            base_ref=PR_BASE_REF,
            state=state,
            opencode_bin=opencode_bin,
            avail_models=avail,
            skip_if_already_reviewed=True,
        )
        if pr_res.get("skipped"):
            return
        if pr_res.get("error"):
            tg_send(f"❌ <b>OpenCode PR #{html.escape(PR_NUMBER)} fallita</b>\n<code>{html.escape(pr_res['error'])}</code>")
            return

        rep = pr_res.get("report") or {"summary_it": pr_res.get("summary", ""), "applied_fixes": []}
        merge_line = (
            f"🔀 <b>PR #{html.escape(PR_NUMBER)} approvata e mergiata automaticamente su <code>{html.escape(PR_BASE_REF)}</code>!</b>"
            if pr_res.get("merged")
            else f"📌 <b>PR #{html.escape(PR_NUMBER)} aperta:</b> {html.escape(str(pr_res.get('merge_msg') or ''))}"
        )
        lines_tg = [
            f"🛠️ <b>OpenCode — Review Pull Request #{html.escape(PR_NUMBER)}</b>",
            f"🧠 Modello: <code>{html.escape(pr_res.get('used_model') or 'n/d')}</code>",
            f"🧪 {pr_res.get('tests_note', '')}",
            merge_line,
            "",
            f"📝 {html.escape(rep.get('summary_it') or '')}",
        ]
        if pr_res.get("conflicts_resolved"):
            lines_tg.append("🔧 Conflitti di merge risolti automaticamente prima del merge.")
        if pr_res.get("auto_applied_proposals"):
            lines_tg.append("\n<b>⚡ Proposte consigliate applicate in automatico:</b>")
            for ap in pr_res["auto_applied_proposals"][:4]:
                lines_tg.append(f"• {html.escape(ap['title'])} (<code>{html.escape(ap['selected_option'])}</code>)")
        if pr_res.get("changed_files"):
            lines_tg.append(f"\n📁 <b>Modifiche applicate alla PR:</b> <code>{html.escape(', '.join(pr_res['changed_files'][:10]))}</code>")
        tg_send("\n".join(lines_tg))
        return

    # =========================================================================
    # RAMO 2: AUDIT ANALITICO PERIODICO / SU RICHIESTA (all | apply | custom)
    #         -> auto-applica proposte consigliate -> branch dedicato -> PR -> review/conflitti -> merge su main
    # =========================================================================
    if effective_mode == "all":
        try:
            reconciled = reconcile_stale_opencode_prs()
            if reconciled:
                print(f"🧹 [OpenCode] Riconciliate PR aperte: {'; '.join(reconciled)}")
        except Exception as exc:
            print(f"[OpenCode] Riconciliazione PR saltata: {exc}")

    target_proposal = None
    if effective_mode == "apply":
        target_proposal = next((p for p in proposals if str(p.get("id")) == PROPOSAL_ID), None)
        if not target_proposal:
            tg_send(f"❌ <b>OpenCode Apply:</b> proposta <code>{html.escape(PROPOSAL_ID)}</code> non trovata.")
            return

    ctx_summary = (
        "Audit analitico completo repository Python"
        if effective_mode == "all"
        else (
            f"Apply proposta: {(target_proposal or {}).get('title', '')}"
            if effective_mode == "apply"
            else f"Istruzione custom: {CUSTOM_INSTRUCTION[:140]}"
        )
    )
    free_models, selection_reason = select_best_models_runtime(
        avail,
        effective_mode=effective_mode,
        context_chars=20000 if effective_mode == "all" else 4000,
        context_summary=ctx_summary,
        state=state,
    )
    print(f"🧠 [OpenCode] Scelta dinamica a runtime ({selection_reason}): {', '.join(free_models[:6])}")

    prompt = build_review_prompt(
        effective_mode,
        proposal=target_proposal,
        selected_option=SELECTED_OPTION,
        custom_instruction=CUSTOM_INSTRUCTION,
    )

    ok_run, used_model, stdout_txt, run_dur = run_opencode_with_fallback(
        prompt, free_models, opencode_bin, state=state, effective_mode=effective_mode
    )
    if not ok_run:
        atomic_write_json(STATE_FILE, state)
        tg_send(
            f"❌ <b>OpenCode Audit fallito</b> (mode=<code>{html.escape(effective_mode)}</code>)\n"
            f"<code>{html.escape(stdout_txt[:350])}</code>"
        )
        if target_proposal:
            target_proposal["status"] = "error"
            atomic_write_json(PROPOSALS_FILE, proposals)
        return

    report = parse_review_report(stdout_txt)
    _cleanup_report_file()

    tests_ok, tests_note, changed_files, rolled_back = verify_and_self_heal_tests(used_model, free_models, opencode_bin)
    record_model_outcome(
        state, used_model, ok=True, tests_ok=tests_ok, duration_s=run_dur, error_msg="" if tests_ok else "unit tests failed"
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    if target_proposal:
        target_proposal["status"] = "applied" if tests_ok else "error"
        target_proposal["applied_at"] = now_iso
        target_proposal["model_used"] = used_model

    # Se ci sono modifiche iniziali o proposte consigliate da applicare in automatico,
    # stacca subito il branch dedicato così ogni step è isolato e protetto da rollback parziali.
    raw_proposals = report.get("decision_proposals") or []
    working_branch = ""
    auto_applied_records: list[dict] = []
    failed_auto_records: list[dict] = []
    pending_card_records: list[dict] = []

    need_branch = (bool(changed_files) and tests_ok) or (AUTO_APPLY_RECOMMENDED and bool(raw_proposals))
    if need_branch:
        slug = re.sub(r"[^a-z0-9]+", "-", str(effective_mode or "audit").lower()).strip("-") or "audit"
        working_branch = f"opencode/{slug}-{int(time.time())}"
        _ensure_git_identity()
        c_br = _run_cmd(["git", "checkout", "-b", working_branch], timeout=30)
        if c_br.returncode == 0:
            if changed_files and tests_ok:
                _run_cmd(["git", "add", "-A"], timeout=30)
                _run_cmd(
                    ["git", "commit", "-m", f"OpenCode {effective_mode}: {report['summary_it'][:64]} [opencode-review]"],
                    timeout=30,
                )
        else:
            working_branch = ""

    if raw_proposals:
        if AUTO_APPLY_RECOMMENDED:
            auto_applied_records, failed_auto_records, extra_files = auto_apply_recommended_proposals(
                raw_proposals,
                used_model=used_model,
                free_models=free_models,
                opencode_bin=opencode_bin,
                state=state,
                commit_each_on_branch=bool(working_branch),
            )
            for cf in extra_files:
                if cf not in changed_files:
                    changed_files.append(cf)
            if auto_applied_records:
                tests_ok = True
                rolled_back = False
                tests_note = f"✅ Suite unit test verde ({len(changed_files)} file aggiornati, {len(auto_applied_records)} proposte consigliate auto-applicate)"
            proposals.extend(auto_applied_records + failed_auto_records)
        else:
            ts = int(time.time())
            for idx, dec in enumerate(raw_proposals, start=1):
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
                pending_card_records.append(rec)

    if len(proposals) > 60:
        proposals = proposals[-60:]

    head_sha = get_head_sha()
    state["initialized"] = True
    if head_sha:
        state["last_reviewed_sha"] = head_sha
    state["last_review_at"] = now_iso
    state["last_mode"] = effective_mode
    state["model_used"] = used_model
    state["last_selection_reason"] = selection_reason
    state["total_reviews"] = int(state.get("total_reviews") or 0) + 1

    # Se il branch dedicato non ha prodotto modifiche al codice, torna pulito su main prima di salvare stato
    has_code_commits = False
    if working_branch:
        ahead_s = _git_output(["rev-list", "--count", f"{PR_BASE_REF}..HEAD"])
        has_code_commits = ahead_s.isdigit() and int(ahead_s) > 0
        if not has_code_commits and not changed_files:
            _run_cmd(["git", "checkout", PR_BASE_REF], timeout=30)
            _run_cmd(["git", "branch", "-D", working_branch], timeout=15)
            working_branch = ""

    atomic_write_json(STATE_FILE, state)
    atomic_write_json(PROPOSALS_FILE, proposals)

    # Se ci sono modifiche al codice: PR -> review PR (con risoluzione conflitti) -> approvazione -> merge su main
    pr_status_line = "ℹ️ Nessuna modifica al codice necessaria (stato aggiornato)."
    if (changed_files or has_code_commits) and tests_ok:
        pr_title = f"OpenCode ({effective_mode}): {report['summary_it'][:70]}"
        pr_body_lines = [
            f"## 🤖 Audit OpenCode (`{effective_mode}` — `{used_model}`)",
            "",
            report["summary_it"],
            "",
            "### Modifiche applicate",
        ] + [f"- {fx}" for fx in (report["applied_fixes"] or changed_files)[:10]]
        if auto_applied_records:
            pr_body_lines.append("")
            pr_body_lines.append("### ⚡ Proposte consigliate applicate in automatico")
            pr_body_lines.extend(
                f"- **{ap['title']}** → opzione `{ap['selected_option']}` ({ap['selected_label']})"
                for ap in auto_applied_records
            )
        if report.get("structure_findings"):
            pr_body_lines.append("")
            pr_body_lines.append("### Verifica struttura file")
            pr_body_lines.extend(f"- {sf}" for sf in report["structure_findings"][:8])

        if working_branch:
            pr_ok, branch_name, pr_num, pr_url = push_branch_and_create_pull_request(
                working_branch, pr_title, "\n".join(pr_body_lines), base_branch=PR_BASE_REF
            )
        else:
            pr_ok, branch_name, pr_num, pr_url = create_branch_and_pull_request(
                effective_mode, pr_title, "\n".join(pr_body_lines), base_branch=PR_BASE_REF
            )

        if pr_ok:
            print(f"🔀 [OpenCode] Aperta PR #{pr_num} ({branch_name}) -> avvio review, conflitti, approvazione e merge autonomi...")
            pr_review = run_pr_review_cycle(
                pr_number=pr_num,
                pr_branch=branch_name,
                base_ref=PR_BASE_REF,
                state=state,
                opencode_bin=opencode_bin,
                avail_models=avail,
                skip_if_already_reviewed=False,
            )
            if pr_review.get("merged"):
                pr_status_line = (
                    f"🔀 <b>Branch <code>{html.escape(branch_name)}</code> → PR #{html.escape(pr_num)} → Review → Approvazione → Merge su <code>{html.escape(PR_BASE_REF)}</code> completato!</b>"
                )
            else:
                pr_status_line = (
                    f"🔀 <b>PR #{html.escape(pr_num)} aperta su <code>{html.escape(branch_name)}</code></b> "
                    f"(<a href=\"{html.escape(pr_url, quote=True)}\">apri PR</a>) — {html.escape(str(pr_review.get('merge_msg') or pr_review.get('error') or 'merge non completato'))}"
                )
        else:
            pr_status_line = f"⚠️ Errore creazione PR su branch dedicato: <code>{html.escape(pr_url[:220])}</code>"

    mode_lbl = {
        "all": "Audit Analitico Autonomo",
        "apply": f"Applicazione {PROPOSAL_ID}",
        "custom": "Istruzione Personalizzata",
    }.get(effective_mode, effective_mode)

    reason_suffix = f" <i>({html.escape(selection_reason)})</i>" if selection_reason else ""
    summary_lines = [
        f"🛠️ <b>OpenCode — {html.escape(mode_lbl)}</b>",
        f"🧠 Modello runtime: <code>{html.escape(used_model)}</code>{reason_suffix}",
        f"🧪 {tests_note}",
        pr_status_line,
        "",
        f"📝 {html.escape(report['summary_it'])}",
    ]
    if report["applied_fixes"] and not rolled_back:
        summary_lines.append("\n<b>Fix &amp; migliorie applicati:</b>")
        for fx in report["applied_fixes"][:6]:
            summary_lines.append(f"• {html.escape(fx)}")
    if auto_applied_records:
        summary_lines.append("\n<b>⚡ Proposte consigliate applicate in automatico:</b>")
        for ap in auto_applied_records[:5]:
            summary_lines.append(
                f"• <b>{html.escape(ap['title'])}</b> → <code>{html.escape(ap['selected_option'])}</code> ({html.escape(ap['selected_label'])})"
            )
    if failed_auto_records:
        summary_lines.append("\n<b>⚠️ Proposte saltate (rollback test/errore):</b>")
        for fp in failed_auto_records[:3]:
            summary_lines.append(f"• {html.escape(fp['title'])}")
    if report.get("structure_findings"):
        summary_lines.append("\n<b>🗂️ Analisi struttura file:</b>")
        for sf in report["structure_findings"][:5]:
            summary_lines.append(f"• {html.escape(sf)}")
    if changed_files:
        summary_lines.append(f"\n📁 <b>File modificati:</b> <code>{html.escape(', '.join(changed_files[:10]))}</code>")

    tg_send("\n".join(summary_lines))

    # Invia schede interattive SOLO se AUTO_APPLY_RECOMMENDED è stato esplicitamente disattivato
    for rec in pending_card_records:
        card_html, markup = build_proposal_telegram_card(rec)
        tg_send(card_html, reply_markup=markup)

    print(
        f"✅ [OpenCode] Completato mode={effective_mode} | model={used_model} ({run_dur}s) | "
        f"files={len(changed_files)} | auto_applied={len(auto_applied_records)}"
    )



if __name__ == "__main__":
    main()
