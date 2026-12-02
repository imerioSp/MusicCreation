"""Scoring deterministico dei modelli e del loro storico di esecuzione."""

import json
import math
import os
from datetime import datetime, timezone


def hours_since_iso(iso_str: str, now_utc: datetime | None = None) -> float | None:
    """Ore trascorse da un timestamp ISO, con fallback a 0 per il futuro."""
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


def estimate_model_capability_score(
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


def compute_history_adjustment(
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

    err_hrs = hours_since_iso(str(stats.get("last_error_at") or ""), now_utc=now_utc)
    if err_hrs is not None and err_hrs < 24.0:
        cooldown_pen = 35.0 * (1.0 - (err_hrs / 24.0))
        perf_delta -= cooldown_pen
        return round(perf_delta, 2), f"cooldown errore ({err_hrs:.0f}h fa)"

    return round(perf_delta, 2), f"storico {successes}/{runs} ok"


def llm_rerank_top_candidates(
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
