"""
Tracciamento persistente della qualità di prompt e modelli AI (0 token extra).
Salva statistiche aggregate in `ai_quality_history.json` e fornisce feedback
a runtime sia al selettore modelli (free_ai_router / opencode_reviewer)
sia a prompt_adapter.py per migliorare prompt e scelta modello a ogni run.
"""
import hashlib
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, TypedDict

from core_utils import atomic_write_json, load_json_safe
from state_paths import state_path

QUALITY_HISTORY_FILE = state_path("ai_quality_history.json")
USAGE_LOG_FILE = state_path("ai_usage_log.json")
BUDGET_CONFIG_FILE = state_path("ai_budget_config.json")
MAX_RECENT_RUNS = 120

_DEFER_WRITES = False
_DIRTY_PATHS: set[str] = set()
_MEM_CACHE: dict[str, dict[str, Any]] = {}


def set_defer_writes(enabled: bool = True) -> None:
    """Abilita/disabilita scrittura differita (accumulo in memoria)."""
    global _DEFER_WRITES
    _DEFER_WRITES = bool(enabled)


def flush_quality_history(history_file: str | Path | None = None) -> None:
    """Scrive su disco una sola volta i dati accumulati (se dirty)."""
    if history_file is not None:
        paths = [str(_resolve_path(history_file))]
    else:
        paths = list(_DIRTY_PATHS)
    for p in paths:
        data = _MEM_CACHE.get(p)
        if not data or p not in _DIRTY_PATHS:
            continue
        try:
            atomic_write_json(p, data)
            _DIRTY_PATHS.discard(p)
        except Exception as exc:
            print(f"[AI Quality Tracker] Flush saltato: {exc}")

_REFUSAL_RE = re.compile(
    r"(?i)\b(?:as an ai language model|i cannot fulfill|i'm sorry, i can't|non posso soddisfare questa richiesta)\b"
)


def _is_testing_without_override(history_file: str | Path | None) -> bool:
    return (
        history_file is None
        and os.environ.get("TESTING", "").strip() == "1"
        and os.environ.get("AI_QUALITY_TRACKER_FORCE", "").strip() != "1"
    )


def _resolve_path(history_file: str | Path | None = None) -> Path:
    return Path(history_file) if history_file is not None else Path(QUALITY_HISTORY_FILE)


def load_quality_history(history_file: str | Path | None = None) -> dict[str, Any]:
    if _is_testing_without_override(history_file):
        return {}
    data = load_json_safe(str(_resolve_path(history_file)), {})
    return data if isinstance(data, dict) else {}


def _prompt_fingerprint(prompt_text: str) -> str:
    clean = re.sub(r"\s+", " ", str(prompt_text or "").strip())[:1200]
    return hashlib.sha1(clean.encode("utf-8", errors="ignore"), usedforsecurity=False).hexdigest()[:12]


def evaluate_text_quality(
    text: str,
    *,
    ok: bool = True,
    schema_valid: bool = True,
    wants_json: bool = False,
    min_text_chars: int = 0,
    latency_s: float = 0.0,
) -> tuple[float, list[str]]:
    """Calcola un punteggio oggettivo 0..100 per output testuali/JSON (0 token AI)."""
    issues: list[str] = []
    if not ok:
        return 0.0, ["api_error"]

    s = str(text or "").strip()
    if not s:
        return 5.0, ["empty_output"]

    score = 72.0
    if wants_json:
        if schema_valid:
            score += 18.0
        else:
            score -= 42.0
            issues.append("schema_invalid")
    else:
        score += 12.0

    if min_text_chars > 0 and len(s) < min_text_chars:
        score -= 35.0
        issues.append("too_short")
    elif len(s) >= max(40, min_text_chars):
        score += 6.0

    if "<think>" in s.lower():
        score -= 12.0
        issues.append("leaked_think_tags")

    if _REFUSAL_RE.search(s[:400]):
        score -= 30.0
        issues.append("refusal_boilerplate")

    if latency_s > 0:
        if latency_s <= 8.0:
            score += 4.0
        elif latency_s >= 35.0:
            score -= 10.0
            issues.append("high_latency")

    return round(max(0.0, min(100.0, score)), 1), issues


def evaluate_media_quality(
    *,
    media_kind: str,
    ok: bool,
    byte_size: int = 0,
    width: int = 0,
    height: int = 0,
    latency_s: float = 0.0,
    issues: list[str] | None = None,
) -> tuple[float, list[str]]:
    """Calcola un punteggio oggettivo 0..100 per output immagine o musica/audio."""
    out_issues = list(issues or [])
    if not ok:
        return 0.0, out_issues or ["media_generation_failed"]

    score = 70.0
    if media_kind == "image_gen":
        if width >= 1024 and height >= 1024:
            score += 20.0
        elif width >= 512 and height >= 512:
            score += 12.0
        elif width > 0:
            score -= 25.0
            out_issues.append("low_resolution")
        if byte_size >= 40_000:
            score += 6.0
        elif byte_size < 15_000:
            score -= 30.0
            out_issues.append("tiny_image_payload")
    else:
        if byte_size >= 200_000:
            score += 20.0
        elif byte_size >= 50_000:
            score += 12.0
        else:
            score -= 35.0
            out_issues.append("tiny_audio_payload")

    if latency_s > 0 and latency_s <= 20.0:
        score += 4.0
    elif latency_s > 60.0:
        score -= 6.0
        out_issues.append("high_latency")

    return round(max(0.0, min(100.0, score)), 1), out_issues


def evaluate_code_review_quality(
    *,
    ok: bool,
    tests_ok: bool,
    duration_s: float = 0.0,
    had_error: bool = False,
) -> tuple[float, list[str]]:
    """Calcola un punteggio oggettivo 0..100 per run di code review / fix / conflitti."""
    if not ok:
        return 0.0, ["opencode_failed"]
    issues: list[str] = []
    score = 88.0 if tests_ok else 32.0
    if not tests_ok:
        issues.append("tests_failed")
    if had_error:
        score -= 10.0
        issues.append("error_note")
    if duration_s > 0:
        if duration_s <= 60.0:
            score += 8.0
        elif duration_s >= 240.0:
            score -= 12.0
            issues.append("high_latency")
    return round(max(0.0, min(100.0, score)), 1), issues


def record_run(
    *,
    task_kind: str,
    provider: str,
    model_id: str,
    prompt_profile: str = "default",
    prompt_text: str = "",
    prompt_trimmed: bool = False,
    ok: bool = True,
    quality_score: float = 80.0,
    latency_s: float = 0.0,
    issues: list[str] | None = None,
    fallback_from: str = "",
    history_file: str | Path | None = None,
) -> dict[str, Any]:
    """Registra la qualità di modello e prompt per l'esecuzione corrente e aggiorna le medie storiche."""
    now_iso = datetime.now(timezone.utc).isoformat()
    norm_task = str(task_kind or "text").strip().lower()
    norm_prov = str(provider or "unknown").strip().lower()
    norm_model = str(model_id or "unknown").strip()
    norm_prof = str(prompt_profile or "default").strip().lower()
    iss = [str(x) for x in (issues or []) if str(x).strip()][:6]
    q_val = round(max(0.0, min(100.0, float(quality_score))), 1)
    lat_val = round(max(0.0, float(latency_s or 0.0)), 2)

    entry = {
        "timestamp": now_iso,
        "task_kind": norm_task,
        "provider": norm_prov,
        "model_id": norm_model,
        "prompt_profile": norm_prof,
        "prompt_hash": _prompt_fingerprint(prompt_text),
        "prompt_chars": len(str(prompt_text or "")),
        "prompt_trimmed": bool(prompt_trimmed),
        "ok": bool(ok),
        "quality_score": q_val,
        "latency_s": lat_val,
        "issues": iss,
        "fallback_from": str(fallback_from or ""),
    }

    if _is_testing_without_override(history_file):
        return entry

    path = _resolve_path(history_file)
    pkey = str(path)
    if _DEFER_WRITES and pkey in _MEM_CACHE:
        data = _MEM_CACHE[pkey]
    else:
        data = load_quality_history(path)
    model_q = data.setdefault("model_quality", {})
    prompt_q = data.setdefault("prompt_quality", {})
    recent = data.setdefault("recent_runs", [])
    if not isinstance(model_q, dict):
        model_q = {}
        data["model_quality"] = model_q
    if not isinstance(prompt_q, dict):
        prompt_q = {}
        data["prompt_quality"] = prompt_q
    if not isinstance(recent, list):
        recent = []
        data["recent_runs"] = recent

    m_key = f"{norm_task}|{norm_prov}|{norm_model}"
    m_rec = model_q.get(m_key) if isinstance(model_q.get(m_key), dict) else {}
    prev_runs = int(m_rec.get("runs") or 0)
    new_runs = prev_runs + 1
    prev_q_raw = m_rec.get("avg_quality")
    prev_q = float(prev_q_raw) if prev_q_raw is not None else q_val
    prev_lat_raw = m_rec.get("avg_latency_s")
    prev_lat = float(prev_lat_raw) if prev_lat_raw is not None else lat_val
    alpha = 0.35 if prev_runs >= 3 else (1.0 / new_runs)
    new_avg_q = round(prev_q * (1.0 - alpha) + q_val * alpha, 1)
    new_avg_lat = round(prev_lat * (1.0 - alpha) + lat_val * alpha, 2) if lat_val > 0 else prev_lat

    m_rec.update({
        "task_kind": norm_task,
        "provider": norm_prov,
        "model_id": norm_model,
        "runs": new_runs,
        "ok_runs": int(m_rec.get("ok_runs") or 0) + (1 if ok else 0),
        "schema_failures": int(m_rec.get("schema_failures") or 0) + (1 if "schema_invalid" in iss else 0),
        "consecutive_schema_failures": (
            int(m_rec.get("consecutive_schema_failures") or 0) + 1
            if "schema_invalid" in iss
            else (0 if ok else int(m_rec.get("consecutive_schema_failures") or 0))
        ),
        "schema_banned_until": (
            (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()
            if ("schema_invalid" in iss and int(m_rec.get("consecutive_schema_failures") or 0) + 1 >= 2)
            else ("" if (ok and "schema_invalid" not in iss) else str(m_rec.get("schema_banned_until") or ""))
        ),
        "quality_rejections": int(m_rec.get("quality_rejections") or 0) + (1 if (not ok or q_val < 55.0) else 0),
        "avg_quality": new_avg_q,
        "avg_latency_s": new_avg_lat,
        "last_used_at": now_iso,
        "last_error_at": now_iso if not ok else str(m_rec.get("last_error_at") or ""),
    })
    model_q[m_key] = m_rec

    p_key = f"{norm_task}|{norm_prof}|{norm_model}"
    p_rec = prompt_q.get(p_key) if isinstance(prompt_q.get(p_key), dict) else {}
    p_prev = int(p_rec.get("runs") or 0)
    p_new = p_prev + 1
    p_alpha = 0.35 if p_prev >= 3 else (1.0 / p_new)
    p_prev_q_raw = p_rec.get("avg_quality")
    p_prev_q = float(p_prev_q_raw) if p_prev_q_raw is not None else q_val
    p_avg_q = round(p_prev_q * (1.0 - p_alpha) + q_val * p_alpha, 1)
    p_schema_fails = int(p_rec.get("schema_failures") or 0) + (1 if "schema_invalid" in iss else 0)
    p_low_q = int(p_rec.get("low_quality_runs") or 0) + (1 if q_val < 60.0 else 0)
    p_slow = int(p_rec.get("high_latency_runs") or 0) + (1 if "high_latency" in iss else 0)

    p_rec.update({
        "task_kind": norm_task,
        "prompt_profile": norm_prof,
        "model_id": norm_model,
        "runs": p_new,
        "avg_quality": p_avg_q,
        "schema_failures": p_schema_fails,
        "low_quality_runs": p_low_q,
        "high_latency_runs": p_slow,
        "trimmed_runs": int(p_rec.get("trimmed_runs") or 0) + (1 if prompt_trimmed else 0),
        "last_used_at": now_iso,
        "last_issues": iss,
    })
    prompt_q[p_key] = p_rec

    recent.append(entry)
    data["recent_runs"] = recent[-MAX_RECENT_RUNS:]
    data["updated_at"] = now_iso
    pkey = str(path)
    if _DEFER_WRITES:
        _MEM_CACHE[pkey] = data
        _DIRTY_PATHS.add(pkey)
    else:
        try:
            atomic_write_json(pkey, data)
        except Exception as exc:
            print(f"[AI Quality Tracker] Salvataggio saltato: {exc}")
    return entry


def get_model_quality_adjustment(
    provider: str,
    model_id: str,
    task_kind: str = "text",
    *,
    history_file: str | Path | None = None,
) -> float:
    data = load_quality_history(history_file)
    model_q = data.get("model_quality")
    if not isinstance(model_q, dict) or not model_q:
        return 0.0

    norm_task = str(task_kind or "text").strip().lower()
    norm_prov = str(provider or "").strip().lower()
    norm_model = str(model_id or "").strip()

    rec = model_q.get(f"{norm_task}|{norm_prov}|{norm_model}")
    if not isinstance(rec, dict):
        short_id = norm_model.split("/", 1)[1] if norm_model.startswith(("opencode/", "openrouter/")) else norm_model
        for _k, v in model_q.items():
            if not isinstance(v, dict):
                continue
            if v.get("task_kind") == norm_task and (
                v.get("model_id") in (norm_model, short_id) or str(v.get("model_id") or "").endswith(f"/{short_id}")
            ):
                rec = v
                break
    if not isinstance(rec, dict):
        return 0.0

    runs = int(rec.get("runs") or 0)
    if runs <= 0:
        return 0.0

    avg_q_raw = rec.get("avg_quality")
    avg_q = float(avg_q_raw) if avg_q_raw is not None else 70.0
    ok_rate = int(rec.get("ok_runs") or 0) / runs
    conf = min(1.0, runs / 4.0)
    delta = ((avg_q - 70.0) * 0.45 + (ok_rate - 0.75) * 20.0) * conf

    schema_rate = int(rec.get("schema_failures") or 0) / runs
    if schema_rate > 0.2:
        delta -= 10.0 * conf

    return round(max(-28.0, min(18.0, delta)), 2)


def get_prompt_tuning_hints(
    model_id: str,
    task_kind: str = "text",
    prompt_profile: str = "default",
    *,
    history_file: str | Path | None = None,
) -> dict[str, Any]:
    neutral = {
        "strict_json_boost": False,
        "temperature_cap": None,
        "budget_scale": 1.0,
        "extra_directives": [],
    }
    data = load_quality_history(history_file)
    prompt_q = data.get("prompt_quality")
    if not isinstance(prompt_q, dict) or not prompt_q:
        return neutral

    norm_task = str(task_kind or "text").strip().lower()
    norm_prof = str(prompt_profile or "default").strip().lower()
    norm_model = str(model_id or "").strip()

    rec = prompt_q.get(f"{norm_task}|{norm_prof}|{norm_model}")
    if not isinstance(rec, dict):
        return neutral

    runs = int(rec.get("runs") or 0)
    if runs < 2:
        return neutral

    hints = dict(neutral)
    directives: list[str] = []

    schema_fail_rate = int(rec.get("schema_failures") or 0) / runs
    low_q_rate = int(rec.get("low_quality_runs") or 0) / runs
    slow_rate = int(rec.get("high_latency_runs") or 0) / runs
    avg_q_raw = rec.get("avg_quality")
    avg_q = float(avg_q_raw) if avg_q_raw is not None else 80.0

    if schema_fail_rate >= 0.15:
        hints["strict_json_boost"] = True
        hints["temperature_cap"] = 0.1
        directives.append(
            "ADATTAMENTO QUALITÀ STORICA: nei run precedenti si sono verificati errori di formato JSON; "
            "emetti SOLO l'oggetto JSON puro con tutte le chiavi obbligatorie e zero testo esterno."
        )

    if low_q_rate >= 0.25 or avg_q < 65.0:
        directives.append(
            "ADATTAMENTO QUALITÀ STORICA: produci una risposta completa, specifica e priva di scorciatoie o rifiuti generici."
        )

    if slow_rate >= 0.25:
        hints["budget_scale"] = 0.8
        directives.append(
            "ADATTAMENTO LATENZA: sii essenziale e vai dritto al risultato finale senza prolissità."
        )

    hints["extra_directives"] = directives
    return hints


def record_domain_feedback(
    *,
    task_kind: str,
    provider: str,
    model_id: str,
    positive: bool,
    score_override: float | None = None,
    reason: str = "",
    history_file: str | Path | None = None,
) -> dict[str, Any] | None:
    """
    Aggiorna `ai_quality_history.json` con un segnale di qualità reale di dominio
    (es. approvazione/scarto su Telegram, rating Audio/Cover Top/Low, delta CTR/retention YouTube).
    """
    if _is_testing_without_override(history_file):
        return None
    q_score = float(score_override) if score_override is not None else (92.0 if positive else 28.0)
    q_score = round(max(0.0, min(100.0, q_score)), 1)
    issues = [] if positive else [str(reason or "domain_negative_feedback")[:60]]
    return record_run(
        task_kind=task_kind,
        provider=provider,
        model_id=model_id,
        prompt_profile="domain_feedback",
        ok=positive,
        quality_score=q_score,
        latency_s=0.0,
        issues=issues,
        history_file=history_file,
    )


def get_model_quality_stats(
    provider: str,
    model_id: str,
    task_kind: str = "text",
    *,
    history_file: str | Path | None = None,
) -> dict[str, Any] | None:
    """Restituisce il record storico `model_quality` per (provider, model_id, task_kind) se presente."""
    data = load_quality_history(history_file)
    model_q = data.get("model_quality")
    if not isinstance(model_q, dict) or not model_q:
        return None
    norm_task = str(task_kind or "text").strip().lower()
    norm_prov = str(provider or "").strip().lower()
    norm_model = str(model_id or "").strip()

    rec = model_q.get(f"{norm_task}|{norm_prov}|{norm_model}")
    if isinstance(rec, dict):
        return rec
    short_id = norm_model.split("/", 1)[1] if norm_model.startswith(("opencode/", "openrouter/")) else norm_model
    for v in model_q.values():
        if not isinstance(v, dict):
            continue
        if v.get("task_kind") == norm_task and (
            v.get("model_id") in (norm_model, short_id) or str(v.get("model_id") or "").endswith(f"/{short_id}")
        ):
            return v
    return None


def is_model_schema_banned(
    provider: str,
    model_id: str,
    task_kind: str = "text",
    *,
    history_file: str | Path | None = None,
    now_utc: datetime | None = None,
) -> bool:
    """True se il modello ha fallito il parsing JSON 2+ volte consecutive ed è in ban 24h."""
    rec = get_model_quality_stats(provider, model_id, task_kind, history_file=history_file)
    if not isinstance(rec, dict):
        return False
    until_raw = str(rec.get("schema_banned_until") or "").strip()
    if not until_raw:
        return False
    try:
        until_dt = datetime.fromisoformat(until_raw.replace("Z", "+00:00"))
        if until_dt.tzinfo is None:
            until_dt = until_dt.replace(tzinfo=timezone.utc)
        now_dt = now_utc or datetime.now(timezone.utc)
        return now_dt < until_dt
    except Exception:
        return False


class AIUsageLogEntry(TypedDict):
    timestamp: str
    module_name: str
    model_name: str
    prompt_tokens: int
    completion_tokens: int
    estimated_cost: float


class AIBudgetThresholdConfig(TypedDict):
    daily_token_limit: int
    monthly_token_limit: int
    fallback_to_free_router: bool
    pause_non_critical_crons: bool


class AIBudgetExceeded(RuntimeError):
    """Eccezione gestita sollevata al superamento delle soglie di budget AI."""


class AIUsageTracker:
    @staticmethod
    def log_usage(
        module_name: str,
        prompt_tokens: int,
        completion_tokens: int,
        model_name: str,
        cost: float,
        log_file: str | Path | None = None,
    ) -> None:
        path = Path(log_file) if log_file is not None else Path(USAGE_LOG_FILE)
        data = load_json_safe(str(path), [])
        if not isinstance(data, list):
            data = []
        entry: AIUsageLogEntry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "module_name": str(module_name or "default"),
            "model_name": str(model_name or "unknown"),
            "prompt_tokens": max(0, int(prompt_tokens or 0)),
            "completion_tokens": max(0, int(completion_tokens or 0)),
            "estimated_cost": max(0.0, float(cost or 0.0)),
        }
        data.append(entry)
        try:
            atomic_write_json(str(path), data[-2000:])
        except Exception as exc:
            print(f"[AIUsageTracker] Salvataggio log fallito: {exc}")

    @staticmethod
    def get_aggregated_report(period: str = "daily", log_file: str | Path | None = None) -> dict[str, Any]:
        period_norm = str(period or "daily").strip().lower()
        path = Path(log_file) if log_file is not None else Path(USAGE_LOG_FILE)
        data = load_json_safe(str(path), [])
        if not isinstance(data, list):
            return {"period": period_norm, "total_cost": 0.0, "total_tokens": 0, "modules": {}}

        now = datetime.now(timezone.utc)
        filtered: list[dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            ts_str = item.get("timestamp")
            if not ts_str:
                continue
            try:
                dt = datetime.fromisoformat(str(ts_str).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if period_norm == "daily" and dt.date() != now.date():
                    continue
                if period_norm == "monthly" and (dt.year != now.year or dt.month != now.month):
                    continue
                filtered.append(item)
            except Exception:
                continue

        total_cost = 0.0
        total_tokens = 0
        modules: dict[str, dict[str, Any]] = {}
        for item in filtered:
            mod = str(item.get("module_name") or "unknown")
            p_tok = max(0, int(item.get("prompt_tokens") or 0))
            c_tok = max(0, int(item.get("completion_tokens") or 0))
            cost = max(0.0, float(item.get("estimated_cost") or 0.0))
            toks = p_tok + c_tok
            total_cost += cost
            total_tokens += toks

            m_rec = modules.setdefault(
                mod,
                {"total_cost": 0.0, "total_tokens": 0, "prompt_tokens": 0, "completion_tokens": 0, "calls": 0},
            )
            m_rec["total_cost"] += cost
            m_rec["total_tokens"] += toks
            m_rec["prompt_tokens"] += p_tok
            m_rec["completion_tokens"] += c_tok
            m_rec["calls"] += 1

        for m_rec in modules.values():
            m_rec["total_cost"] = round(float(m_rec["total_cost"]), 6)

        return {
            "period": period_norm,
            "total_cost": round(total_cost, 4),
            "total_tokens": total_tokens,
            "modules": modules,
        }


class AIUsageRouter:
    @staticmethod
    def check_and_route(
        module_name: str,
        estimated_tokens: int = 0,
        config_file: str | Path | None = None,
        log_file: str | Path | None = None,
    ) -> dict[str, Any]:
        cfg_path = Path(config_file) if config_file is not None else Path(BUDGET_CONFIG_FILE)
        default_cfg: AIBudgetThresholdConfig = {
            "daily_token_limit": 100000,
            "monthly_token_limit": 2000000,
            "fallback_to_free_router": True,
            "pause_non_critical_crons": True,
        }
        cfg_raw = load_json_safe(str(cfg_path), default_cfg)
        cfg: dict[str, Any] = cfg_raw if isinstance(cfg_raw, dict) else dict(default_cfg)

        raw_daily = cfg.get("daily_token_limit")
        raw_monthly = cfg.get("monthly_token_limit")
        daily_limit = int(raw_daily) if raw_daily is not None else 100000
        monthly_limit = int(raw_monthly) if raw_monthly is not None else 2000000
        fallback = bool(cfg.get("fallback_to_free_router", True))
        pause_crons = bool(cfg.get("pause_non_critical_crons", True))

        daily_rep = AIUsageTracker.get_aggregated_report("daily", log_file=log_file)
        monthly_rep = AIUsageTracker.get_aggregated_report("monthly", log_file=log_file)

        current_daily_tokens = int(daily_rep.get("total_tokens") or 0)
        current_monthly_tokens = int(monthly_rep.get("total_tokens") or 0)
        est_tokens = max(0, int(estimated_tokens or 0))

        exceeded = False
        reason = ""
        if current_daily_tokens + est_tokens > daily_limit:
            exceeded = True
            reason = f"Daily token limit exceeded ({current_daily_tokens}/{daily_limit})"
        elif current_monthly_tokens + est_tokens > monthly_limit:
            exceeded = True
            reason = f"Monthly token limit exceeded ({current_monthly_tokens}/{monthly_limit})"

        if exceeded:
            if pause_crons and str(module_name).strip().lower() in {"cron", "social_audit", "batch_sync"}:
                raise AIBudgetExceeded(
                    f"Cron non critico in pausa per superamento budget: {reason}"
                )
            if fallback:
                return {
                    "routed_model": "free_router/default",
                    "forced_free": True,
                    "exceeded": True,
                    "reason": reason,
                }
            raise AIBudgetExceeded(
                f"Limite budget AI superato e fallback disabilitato: {reason}"
            )

        return {
            "routed_model": "standard",
            "forced_free": False,
            "exceeded": False,
            "reason": "Within budget limits",
        }

