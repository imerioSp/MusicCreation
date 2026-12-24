"""Helper puri per OpenCode review: parsing del report, import e formattazione diff.

Questo modulo non esegue comandi git né legge i file di stato runtime: riceve
input già raccolti e restituisce strutture/testi deterministici. L'unico I/O è
la lettura opzionale del report prodotto dalla review (`.opencode_review_report.json`).
In questo modo le parti più delicate della review (normalizzazione report e
budget del diff) sono testabili in isolamento, mentre `opencode_reviewer.py`
resta l'entrypoint che parla con git, OpenCode e i workflow.
"""
from __future__ import annotations

import ast
import copy
import json
import os
import re
from pathlib import Path

DEFAULT_REPORT_FILE = ".opencode_review_report.json"
CODE_EXTENSIONS = (".py", ".yml", ".yaml", ".sh", ".toml", ".txt")
CODE_EXACT_NAMES = ("vercel.json", "opencode.json", "requirements.txt", "pyproject.toml")


def is_code_file(path_str: str) -> bool:
    """Indica se un path va incluso nel contesto diff della code review."""
    p = str(path_str or "").strip().lower()
    if not p:
        return False
    base = os.path.basename(p)
    if base in CODE_EXACT_NAMES:
        return True
    if p.startswith("yt_audit_previews/") or p.startswith("output/"):
        return False
    return p.endswith(CODE_EXTENSIONS)


def extract_python_imports(py_path: Path) -> set[str]:
    """Estrae i nomi dei moduli importati da un file Python via AST (tollerante a SyntaxError)."""
    try:
        tree = ast.parse(py_path.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, SyntaxError, ValueError):
        return set()

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = str(alias.name or "").strip()
                if name:
                    imported.add(name)
                    imported.add(name.split(".")[0])
                    imported.add(name.split(".")[-1])
        elif isinstance(node, ast.ImportFrom):
            mod = str(node.module or "").strip()
            if mod:
                imported.add(mod)
                imported.add(mod.split(".")[0])
                imported.add(mod.split(".")[-1])
            for alias in node.names:
                aname = str(alias.name or "").strip()
                if aname and aname != "*":
                    imported.add(aname)
                    if mod:
                        imported.add(f"{mod}.{aname}")
    return imported


def default_review_report() -> dict:
    """Report di fallback usato quando OpenCode non produce JSON valido."""
    return {
        "summary_it": "Review completata da OpenCode.",
        "applied_fixes": [],
        "structure_findings": [],
        "tests_reviewed": "",
        "decision_proposals": [],
    }


def extract_report_json(stdout_text: str = "") -> dict | None:
    """Estrae il primo oggetto JSON valido con `summary_it` dallo stdout di OpenCode."""
    if not stdout_text:
        return None
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", stdout_text):
        try:
            parsed, _ = decoder.raw_decode(stdout_text, match.start())
        except ValueError:
            continue
        if isinstance(parsed, dict) and "summary_it" in parsed:
            return parsed
    return None


def _as_list(value: object) -> list:
    """Restituisce ``value`` solo se è già una lista, altrimenti lista vuota.

    I report generati da LLM possono contenere dict/stringhe al posto di liste:
    senza questo guard lo slicing (`[:4]`) andrebbe in TypeError rompendo la review.
    """
    return value if isinstance(value, list) else []


def normalize_review_report(raw_data: object, default: dict | None = None) -> dict:
    """Normalizza il report grezzo (file o stdout) con limiti di lunghezza e opzioni valide."""
    base = copy.deepcopy(default) if isinstance(default, dict) else default_review_report()
    if not isinstance(raw_data, dict):
        return base

    proposals_clean = []
    for item in _as_list(raw_data.get("decision_proposals"))[:4]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:90]
        context = str(item.get("context") or "").strip()[:300]
        opts = []
        for idx, option in enumerate(_as_list(item.get("options"))):
            if not isinstance(option, dict):
                continue
            key = str(option.get("key") or chr(65 + idx)).strip().upper()[:2]
            label = str(option.get("label") or f"Opzione {key}").strip()[:40]
            desc = str(option.get("description") or "").strip()[:220]
            if label:
                opts.append({"key": key, "label": label, "description": desc})
            if len(opts) >= 4:
                break
        if title and len(opts) >= 2:
            recommended = str(item.get("recommended") or opts[0]["key"]).strip().upper()
            if recommended not in {o["key"] for o in opts}:
                recommended = opts[0]["key"]
            proposals_clean.append({
                "title": title,
                "context": context,
                "options": opts,
                "recommended": recommended,
            })

    return {
        "summary_it": str(raw_data.get("summary_it") or base["summary_it"]).strip()[:600],
        "applied_fixes": [
            str(x).strip()[:200] for x in _as_list(raw_data.get("applied_fixes")) if str(x).strip()
        ][:12],
        "structure_findings": [
            str(x).strip()[:220] for x in _as_list(raw_data.get("structure_findings")) if str(x).strip()
        ][:10],
        "tests_reviewed": str(raw_data.get("tests_reviewed") or "").strip()[:300],
        "decision_proposals": proposals_clean,
    }


def parse_review_report(stdout_text: str = "", report_file: str = DEFAULT_REPORT_FILE) -> dict:
    """Legge il file report (se presente) oppure estrae un blocco JSON da stdout e lo normalizza."""
    raw_data = None
    if report_file and Path(report_file).exists():
        try:
            raw_data = json.loads(Path(report_file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw_data = None

    if raw_data is None:
        raw_data = extract_report_json(stdout_text)

    return normalize_review_report(raw_data)


def commit_touched_files(commits: list[dict]) -> list[str]:
    """Restituisce i file di codice toccati dalle commit, senza duplicati e in ordine."""
    touched: list[str] = []
    for commit in commits or []:
        for path in commit.get("code_files") or []:
            if path not in touched:
                touched.append(path)
    return touched


def format_commits_diff_context(commits: list[dict], diff_txt: str, max_chars: int = 22000) -> str:
    """Formatta elenco commit + diff già raccolto rispettando il budget caratteri."""
    if not commits:
        return ""
    lines = ["COMMIT NON REVISIONATE:"]
    for commit in commits:
        lines.append(
            f"- {commit['short_sha']} ({commit['author']}): {commit['subject']} | "
            f"files: {', '.join(commit['code_files'][:8])}"
        )

    header = "\n".join(lines)
    budget = max(2000, max_chars - len(header) - 80)
    if len(diff_txt) > budget:
        diff_txt = diff_txt[:budget] + "\n... [diff troncato: leggi i file completi direttamente dal workspace]"
    return f"{header}\n\nDIFF CODICE:\n```diff\n{diff_txt}\n```"


def format_pr_diff_context(
    *,
    pr_number: str,
    base_ref: str,
    code_files: list[str],
    commits_raw: str,
    diff_txt: str,
    max_chars: int = 24000,
) -> str:
    """Formatta il contesto della Pull Request con file/commit e diff entro il budget."""
    header_lines = [
        f"PULL REQUEST #{pr_number or 'N/D'} (base: {base_ref})",
        f"FILE CODICE MODIFICATI ({len(code_files)}): {', '.join(code_files[:20])}",
    ]
    if commits_raw:
        header_lines.append("COMMIT NELLA PR:\n" + commits_raw)

    header = "\n".join(header_lines)
    budget = max(2000, max_chars - len(header) - 80)
    if len(diff_txt) > budget:
        diff_txt = diff_txt[:budget] + "\n... [diff troncato: leggi i file completi direttamente dal workspace]"
    return f"{header}\n\nDIFF PULL REQUEST:\n```diff\n{diff_txt}\n```"
