"""Tracciamento di costi e utilizzo delle chiamate AI."""

from datetime import datetime, timezone
import html
import json
from core_utils import atomic_write_json
import os
import requests
import threading
from state_paths import state_path

USAGE_LOG_FILE = state_path("ai_usage_log.json")

# Tariffe standard a pagamento per 1 milione di token (USD), dal 01/01/2027.
# Fonte: https://ai.google.dev/gemini-api/docs/pricing - sovrascrivibili via env
DEFAULT_RATES_PER_1M = {
    "gemini-3.8-flash": {"in": 1.50, "out": 7.50, "cached": 0.15},
    "gemini-3.6-flash": {"in": 1.50, "out": 7.50, "cached": 0.15},
    # Inoltrato automaticamente a gemini-3.6-flash
    "gemini-3.5-flash": {"in": 1.50, "out": 7.50, "cached": 0.15},
    "gemini-3.5-flash-lite": {"in": 0.30, "out": 2.50, "cached": 0.03},
    "gemini-3.1-flash-lite": {"in": 0.25, "out": 1.50, "cached": 0.025},
    # Cache non prezzata separatamente nel listino: vale la tariffa di input
    "gemini-3.1-flash-lite-image": {"in": 0.25, "out": 1.50, "cached": 0.25},
    "gemini-4-hydrogen": {"in": 1.50, "out": 7.50, "cached": 0.075},
    "lyria-3.5": {"in": 0.0, "out": 0.0, "cached": 0.0},
}


def _modality_tokens(um, field: str, modality: str) -> int:
    details = getattr(um, field, None)
    if not isinstance(details, (list, tuple)):
        return 0
    total = 0
    for item in details:
        if isinstance(item, dict):
            kind, count = item.get("modality"), item.get("token_count", item.get("tokenCount"))
        else:
            kind, count = getattr(item, "modality", None), getattr(item, "token_count", None)
        kind = getattr(kind, "value", kind)
        if str(kind or "").upper() == modality:
            total += int(count or 0)
    return total


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return float(default)
    try:
        return float(raw)
    except ValueError:
        return float(default)


class RunUsageTracker:
    def __init__(self, script_name: str):
        self.script_name = script_name
        self.started_at = datetime.now(timezone.utc)
        self.calls = []
        self.by_model = {}
        # Gli audit paralleli chiamano record_response da più worker: serializza le mutazioni.
        self._lock = threading.Lock()

    def record_response(self, model: str, resp, extra_kind: str = "text", search_grounded: bool = False):
        m = str(getattr(resp, "model_used", "") or model or "gemini").strip()
        um = getattr(resp, "usage_metadata", None) if resp is not None else None

        in_tok = int(getattr(um, "prompt_token_count", 0) or 0)
        cached_tok = int(getattr(um, "cached_content_token_count", 0) or 0)
        cand_tok = int(getattr(um, "candidates_token_count", 0) or 0)
        thought_tok = int(getattr(um, "thoughts_token_count", 0) or 0)
        out_tok = cand_tok + thought_tok
        tot_tok = int(getattr(um, "total_token_count", 0) or (in_tok + out_tok))

        billable_in = max(0, in_tok - cached_tok)
        rates = DEFAULT_RATES_PER_1M.get(m, {"in": 0.15, "out": 0.60, "cached": 0.0375})
        is_text_flash = "flash" in m.lower() and "image" not in m.lower() and "lite" not in m.lower()
        in_rate = _env_float("GEMINI_INPUT_PER_1M", rates["in"]) if is_text_flash else rates["in"]
        out_rate = _env_float("GEMINI_OUTPUT_PER_1M", rates["out"]) if is_text_flash else rates["out"]
        cached_rate = _env_float("GEMINI_CACHED_PER_1M", rates["cached"]) if is_text_flash else rates["cached"]

        cost_usd = (
            (billable_in / 1_000_000.0) * in_rate
            + (cached_tok / 1_000_000.0) * cached_rate
            + (out_tok / 1_000_000.0) * out_rate
        )
        if m == "gemini-3.1-flash-lite":
            # Input audio $0.50, input audio in cache $0.05 per 1M token
            audio_cached = min(cached_tok, _modality_tokens(um, "cache_tokens_details", "AUDIO"))
            audio_in = min(in_tok, _modality_tokens(um, "prompt_tokens_details", "AUDIO"))
            audio_billable = max(0, min(billable_in, audio_in - audio_cached))
            cost_usd += (audio_billable * (0.50 - in_rate) + audio_cached * (0.05 - cached_rate)) / 1_000_000.0

        if extra_kind == "image":
            if m == "gemini-3.1-flash-lite-image":
                details = getattr(um, "candidates_tokens_details", None)
                if isinstance(details, (list, tuple)) and details:
                    image_tok = min(cand_tok, _modality_tokens(um, "candidates_tokens_details", "IMAGE"))
                else:
                    image_tok = cand_tok
                if image_tok > 0:
                    default_image_cost = image_tok * (30.00 - out_rate) / 1_000_000.0
                elif isinstance(details, (list, tuple)) and details:
                    default_image_cost = 0.0
                else:
                    default_image_cost = 0.0336
                image_override = os.environ.get("GEMINI_IMAGE_COST_USD", "").strip()
                cost_usd += _env_float("GEMINI_IMAGE_COST_USD", default_image_cost) if image_override else default_image_cost
            else:
                cost_usd += _env_float("GEMINI_IMAGE_COST_USD", 0.02)
        elif extra_kind == "audio":
            default_audio_cost = 0.08 if m == "lyria-3.5" else 0.05
            cost_usd += _env_float("GEMINI_AUDIO_COST_USD", default_audio_cost)
        if search_grounded:
            cost_usd += _env_float("GEMINI_SEARCH_COST_USD", 0.0)

        _prov = str(getattr(resp, "provider", "") or "").lower()
        _mlow = m.lower()
        if _prov in ("openrouter_free", "opencode_free", "cloudflare_ai") or _mlow.endswith(":free") or _mlow.endswith("-free") or _mlow == "openrouter/free" or _mlow.startswith("opencode/"):
            cost_usd = 0.0

        with self._lock:
            bucket = self.by_model.setdefault(m, {
                "calls": 0,
                "in_tokens": 0,
                "out_tokens": 0,
                "cached_tokens": 0,
                "total_tokens": 0,
                "cost_usd": 0.0,
                "kinds": [],
            })
            bucket["calls"] += 1
            bucket["in_tokens"] += in_tok
            bucket["out_tokens"] += out_tok
            bucket["cached_tokens"] += cached_tok
            bucket["total_tokens"] += tot_tok
            bucket["cost_usd"] += cost_usd
            if extra_kind not in bucket["kinds"]:
                bucket["kinds"].append(extra_kind)

            self.calls.append({
                "model": m,
                "kind": extra_kind,
                "in_tokens": in_tok,
                "out_tokens": out_tok,
                "total_tokens": tot_tok,
                "cost_usd": round(cost_usd, 6),
            })

    def summary(self) -> dict:
        with self._lock:
            by_model_snapshot = {k: dict(v, kinds=list(v.get("kinds") or [])) for k, v in self.by_model.items()}
        tot_calls = sum(b["calls"] for b in by_model_snapshot.values())
        tot_in = sum(b["in_tokens"] for b in by_model_snapshot.values())
        tot_out = sum(b["out_tokens"] for b in by_model_snapshot.values())
        tot_cached = sum(b["cached_tokens"] for b in by_model_snapshot.values())
        tot_tok = sum(b["total_tokens"] for b in by_model_snapshot.values())
        tot_usd = round(sum(b["cost_usd"] for b in by_model_snapshot.values()), 5)
        fx = _env_float("USD_TO_EUR_RATE", 0.92)
        tot_eur = round(tot_usd * fx, 5)
        return {
            "script": self.script_name,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "calls": tot_calls,
            "input_tokens": tot_in,
            "output_tokens": tot_out,
            "cached_tokens": tot_cached,
            "total_tokens": tot_tok,
            "cost_usd": tot_usd,
            "cost_eur": tot_eur,
            "fx_usd_to_eur": fx,
            "by_model": {
                k: {**v, "cost_usd": round(v["cost_usd"], 5), "cost_eur": round(v["cost_usd"] * fx, 5)}
                for k, v in by_model_snapshot.items()
            },
        }

    def log_and_persist(self, notify_telegram: bool = True) -> dict:
        s = self.summary()
        if s["calls"] == 0:
            print(f"📊 [AI Usage — {self.script_name}] 0 chiamate AI eseguite, salto salvataggio/notifica.")
            return s

        print(
            f"\n📊 [AI Usage — {self.script_name}] chiamate={s['calls']} | "
            f"token={s['total_tokens']} (in={s['input_tokens']}, out={s['output_tokens']}) | "
            f"stima=${s['cost_usd']:.4f} (~€{s['cost_eur']:.4f})"
        )
        for m_name, mb in s["by_model"].items():
            print(
                f"   • {m_name}: {mb['calls']} call | {mb['total_tokens']} tok | "
                f"${mb['cost_usd']:.4f} (~€{mb['cost_eur']:.4f})"
            )

        try:
            existing = []
            if os.path.exists(USAGE_LOG_FILE):
                with open(USAGE_LOG_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, list):
                    existing = loaded
            existing.append(s)
            atomic_write_json(USAGE_LOG_FILE, existing[-200:])
            budget_eur = _env_float("AI_MONTHLY_BUDGET_EUR", 0.0)
            if budget_eur > 0:
                ym = datetime.now(timezone.utc).strftime("%Y-%m")
                month_eur = sum(
                    float(e.get("cost_eur") or 0.0)
                    for e in existing
                    if isinstance(e, dict) and str(e.get("timestamp") or "").startswith(ym)
                )
                s["month_cost_eur"] = round(month_eur, 5)
                s["month_budget_pct"] = round((month_eur / budget_eur) * 100.0, 1)
        except Exception as e:
            print(f"[!] Salvataggio {USAGE_LOG_FILE} non riuscito: {e}")

        env_tg = os.environ.get("AI_USAGE_TELEGRAM_NOTIFY", "").strip().lower()
        if env_tg in ("0", "false", "no", "off"):
            want_tg = False
        elif env_tg in ("1", "true", "yes", "on"):
            want_tg = True
        else:
            want_tg = bool(notify_telegram)
        tg_tok = os.environ.get("TELEGRAM_TOKEN", "").strip()
        tg_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        if want_tg and tg_tok and tg_chat:
            cache_s = f" | cache: {s.get('cached_tokens', 0)}" if s.get("cached_tokens") else ""
            lines = [
                f"📊 <b>Consumo AI — <code>{html.escape(self.script_name)}</code></b>",
                f"• Chiamate: <b>{s['calls']}</b> | Token: <b>{s['total_tokens']}</b> (in: {s['input_tokens']} / out: {s['output_tokens']}{cache_s})",
                f"• Costo stimato: <b>${s['cost_usd']:.4f}</b> (~<b>€{s['cost_eur']:.4f}</b>)",
            ]
            if s.get("month_budget_pct", 0) >= 80.0:
                lines.append(f"⚠️ <b>Budget mese:</b> €{s.get('month_cost_eur', 0):.2f} ({s['month_budget_pct']}%)")
            for m_name, mb in s["by_model"].items():
                lines.append(f"  ↳ <code>{html.escape(m_name)}</code>: {mb['total_tokens']} tok • ~€{mb['cost_eur']:.4f}")
            payload = {
                "chat_id": tg_chat,
                "text": "\n".join(lines)[:3900],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            try:
                r = requests.post(f"https://api.telegram.org/bot{tg_tok}/sendMessage", json=payload, timeout=10)
                if not r.ok and r.status_code == 400:
                    payload.pop("parse_mode", None)
                    requests.post(f"https://api.telegram.org/bot{tg_tok}/sendMessage", json=payload, timeout=10)
            except Exception as exc:
                print(f"[warn][usage_tracker] notifica Telegram fallita: {type(exc).__name__}: {str(exc)[:120]}")
        return s
