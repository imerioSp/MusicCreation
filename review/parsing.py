"""Parsing, validazione e normalizzazione del report JSON di review."""

import json
import re
from pathlib import Path

DEFAULT_REPORT_FILE = ".opencode_review_report.json"

DEFAULT_REPORT = {
    "summary_it": "Review completata da OpenCode.",
    "applied_fixes": [],
    "structure_findings": [],
    "tests_reviewed": "",
    "decision_proposals": [],
}


def extract_report_json(stdout_text: str = "") -> dict | None:
    """Estrae il primo oggetto JSON valido con ``summary_it`` da un output testuale."""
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


def normalize_review_report(raw_data, default: dict | None = None) -> dict:
    """Normalizza un report grezzo nella struttura pubblica, senza I/O."""
    base = default if default is not None else DEFAULT_REPORT
    if not isinstance(raw_data, dict):
        return dict(base)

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
        "summary_it": str(raw_data.get("summary_it") or base["summary_it"]).strip()[:600],
        "applied_fixes": [str(x).strip()[:200] for x in (raw_data.get("applied_fixes") or []) if str(x).strip()][:12],
        "structure_findings": [str(x).strip()[:220] for x in (raw_data.get("structure_findings") or []) if str(x).strip()][:10],
        "tests_reviewed": str(raw_data.get("tests_reviewed") or "").strip()[:300],
        "decision_proposals": proposals_clean,
    }


def parse_review_report(stdout_text: str = "", report_file: str = DEFAULT_REPORT_FILE) -> dict:
    """Legge il file report o estrae un blocco JSON da stdout come fallback."""
    raw_data = None
    if report_file and Path(report_file).exists():
        try:
            raw_data = json.loads(Path(report_file).read_text(encoding="utf-8"))
        except Exception:
            raw_data = None

    if raw_data is None:
        raw_data = extract_report_json(stdout_text)

    return normalize_review_report(raw_data)
