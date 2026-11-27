import base64
import io
import json
import os
import re
import time
from types import SimpleNamespace
from typing import Any

import requests

import prompt_adapter

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENCODE_ZEN_BASE_URL = "https://opencode.ai/zen/v1"

OPENROUTER_FALLBACK_MODELS = [
    "nvidia/nemotron-3-ultra:free",
    "baidu/ernie-5.5-flash-preview:free",
    "nvidia/nemotron-3.5-lightning:free",
    "google/gemma-4-26b-a4b-it:free",
    "openrouter/free",
]

OPENCODE_ZEN_FALLBACK_MODELS = [
    "deepseek-v4.1-flash-free",
    "glm-5.3-flash-free",
    "nemotron-3-ultra-free",
    "x-preview-f-free",
    "nemotron-3.5-lightning-free",
    "big-pickle",
]

CODE_REVIEW_TASK_KINDS = {
    "code_review",
    "pr_review",
    "conflict_resolution",
    "code",
    "code_fix",
}

_EXCLUDE_MODEL_TOKENS = (
    "embed",
    "rerank",
    "whisper",
    "tts",
    "audio",
    "voice",
    "recraft",
    "imagen",
    "flux",
    "1b",
    "1.7b",
    "3b",
    "4b",
)

_GENERAL_MODEL_TOKENS = (
    ("nemotron-3-ultra", 26),
    ("ernie-5.5", 25),
    ("deepseek-v4", 24),
    ("glm-5", 23),
    ("gemma-4-31b", 22),
    ("gemma-4-26b", 21),
    ("qwen3", 20),
    ("deepseek-r1", 19),
    ("nemotron-3.5-super", 19),
    ("nemotron-3.5-lightning", 18),
    ("x-preview-f", 17),
    ("deepseek", 16),
    ("llama-3.3-70b", 15),
    ("big-pickle", 14),
    ("flash", 6),
)

_CODE_MODEL_TOKENS = (
    ("qwen3-coder", 30),
    ("deepseek-v4", 28),
    ("glm-5", 26),
    ("codestral", 25),
    ("devstral", 25),
    ("coder", 22),
    ("deepseek-r1", 21),
    ("nemotron-3-ultra", 20),
    ("big-pickle", 18),
    ("grok-code", 18),
    ("deepseek", 16),
    ("code", 14),
)

# Cache breve solo per evitare chiamate ripetute nello stesso istante; default 120s (0 = discovery a ogni chiamata)
_MODEL_CATALOG_CACHE: dict[str, tuple[float, list[dict]]] = {}
_RUNTIME_HEALTH: dict[str, dict[str, Any]] = {}
_COOLDOWN_SEC = 600.0
_THINK_TAG_RE = re.compile(r"<think>[\s\S]*?</think>\s*", re.IGNORECASE)


class UnifiedAIResponse:
    """Risposta compatibile con l'interfaccia di google.genai (text, parsed, usage_metadata)."""

    def __init__(
        self,
        text: str,
        *,
        parsed: Any = None,
        provider: str = "gemini",
        model_used: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
    ):
        self.text = text or ""
        self.parsed = parsed
        self.provider = provider
        self.model_used = model_used
        self.usage_metadata = SimpleNamespace(
            prompt_token_count=int(prompt_tokens or 0),
            cached_content_token_count=0,
            candidates_token_count=int(completion_tokens or 0),
            thoughts_token_count=0,
            total_token_count=int(total_tokens or (int(prompt_tokens or 0) + int(completion_tokens or 0))),
        )
        self.candidates = []


def is_free_router_enabled() -> bool:
    """Attivo di default in produzione; spento durante TESTING=1 salvo override esplicito."""
    explicit = os.environ.get("FREE_AI_ROUTER_ENABLED", "").strip().lower()
    if explicit in ("1", "true", "yes", "on"):
        return True
    if explicit in ("0", "false", "no", "off"):
        return False
    return os.environ.get("TESTING", "").strip() != "1"


def get_provider_priority(task_kind: str = "text") -> list[str]:
    """
    Regola di priorità provider (sempre modelli free):
      - Code review / PR / fix codice -> priorità OpenCode Free, fallback OpenRouter Free.
      - Tutto il resto                -> priorità OpenRouter Free, fallback OpenCode Free.
    """
    if str(task_kind or "").strip().lower() in CODE_REVIEW_TASK_KINDS:
        return ["opencode_free", "openrouter_free"]
    return ["openrouter_free", "opencode_free"]


def _http_get_json(url: str, *, headers: dict | None = None, timeout: int = 10) -> dict:
    if os.environ.get("TESTING") == "1" and os.environ.get("FREE_AI_ROUTER_ALLOW_HTTP") != "1":
        raise RuntimeError(f"BLOCCATO: richiesta HTTP reale verso {url} durante i test unitari.")
    r = requests.get(url, headers=headers, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    return data if isinstance(data, dict) else {}


def _http_post_json(url: str, *, headers: dict, payload: dict, timeout: int = 75) -> dict:
    if os.environ.get("TESTING") == "1" and os.environ.get("FREE_AI_ROUTER_ALLOW_HTTP") != "1":
        raise RuntimeError(f"BLOCCATO: chiamata AI reale verso {url} durante i test unitari.")
    r = requests.post(url, headers=headers, json=payload, timeout=timeout)
    if not r.ok:
        raise RuntimeError(f"HTTP {r.status_code}: {(r.text or '')[:260]}")
    data = r.json()
    return data if isinstance(data, dict) else {}


def record_runtime_health(provider: str, model_id: str, *, ok: bool, latency_s: float = 0.0) -> None:
    """Aggiorna lo stato di salute in memoria per evitare modelli free in rate-limit o lenti."""
    key = f"{provider}:{model_id}"
    rec = _RUNTIME_HEALTH.setdefault(
        key, {"ok": 0, "err": 0, "avg_latency_s": 0.0, "last_err_ts": 0.0}
    )
    if ok:
        prev_ok = int(rec["ok"])
        rec["ok"] = prev_ok + 1
        if latency_s > 0:
            rec["avg_latency_s"] = ((float(rec["avg_latency_s"]) * prev_ok) + latency_s) / (prev_ok + 1)
    else:
        rec["err"] = int(rec["err"]) + 1
        rec["last_err_ts"] = time.monotonic()


def _health_adjustment(provider: str, model_id: str) -> float:
    rec = _RUNTIME_HEALTH.get(f"{provider}:{model_id}")
    if not rec:
        return 2.0  # leggero bonus esplorazione per candidati non ancora testati
    delta = 0.0
    ok_n = int(rec.get("ok") or 0)
    err_n = int(rec.get("err") or 0)
    tot = ok_n + err_n
    if tot > 0:
        rate = (ok_n + 1.0) / (tot + 2.0)
        delta += (rate - 0.5) * 24.0
    avg_lat = float(rec.get("avg_latency_s") or 0.0)
    if avg_lat > 0:
        if avg_lat < 8.0:
            delta += 4.0
        elif avg_lat > 30.0:
            delta -= 6.0
    last_err = float(rec.get("last_err_ts") or 0.0)
    if last_err > 0:
        elapsed = max(0.0, time.monotonic() - last_err)
        if elapsed < _COOLDOWN_SEC:
            delta -= 45.0 * (1.0 - (elapsed / _COOLDOWN_SEC))
    return round(delta, 2)


def _score_free_model(
    model_id: str,
    *,
    provider: str = "openrouter_free",
    task_kind: str = "text",
    context_length: int = 0,
    context_chars: int = 0,
    wants_json: bool = False,
) -> float:
    low = str(model_id or "").lower()
    if any(tok in low for tok in _EXCLUDE_MODEL_TOKENS):
        return -100.0
    score = 50.0
    is_code = str(task_kind or "").strip().lower() in CODE_REVIEW_TASK_KINDS
    token_weights = _CODE_MODEL_TOKENS if is_code else _GENERAL_MODEL_TOKENS
    for tok, bonus in token_weights:
        if tok in low:
            score += bonus

    if wants_json and any(tok in low for tok in ("deepseek", "nemotron", "glm", "qwen", "ernie", "gemma-4")):
        score += 5.0

    # Contesto reale commisurato alla dimensione dell'input
    heavy = context_chars >= 12000 or is_code
    if context_length >= 500_000:
        score += 14.0 if heavy else 8.0
    elif context_length >= 200_000:
        score += 9.0 if heavy else 5.0
    elif context_length >= 100_000:
        score += 4.0
    elif 0 < context_length < 32_000:
        score -= 14.0 if heavy else 8.0

    score += _health_adjustment(provider, model_id)
    return round(score, 2)


def _get_cache_ttl() -> float:
    try:
        return max(0.0, float(os.environ.get("FREE_AI_DISCOVERY_TTL_SEC", "120")))
    except ValueError:
        return 120.0


def _fetch_openrouter_free_catalog(force_refresh: bool = False) -> list[dict]:
    ttl = _get_cache_ttl()
    now = time.monotonic()
    cached = _MODEL_CATALOG_CACHE.get("openrouter")
    if not force_refresh and ttl > 0 and cached and (now - cached[0]) < ttl:
        return list(cached[1])

    catalog: list[dict] = []
    try:
        data = _http_get_json(f"{OPENROUTER_BASE_URL}/models", timeout=8)
        for item in data.get("data") or []:
            if not isinstance(item, dict):
                continue
            mid = str(item.get("id") or "").strip()
            if not mid or mid == "openrouter/free":
                continue
            pricing = item.get("pricing") or {}
            try:
                p_in = float(pricing.get("prompt", "1") or 0.0)
                p_out = float(pricing.get("completion", "1") or 0.0)
            except (TypeError, ValueError):
                p_in, p_out = 1.0, 1.0
            if not (mid.endswith(":free") or (p_in == 0.0 and p_out == 0.0)):
                continue
            catalog.append({"id": mid, "context_length": int(item.get("context_length") or 0)})
    except Exception:
        catalog = []

    if not catalog:
        catalog = [{"id": m, "context_length": 128_000} for m in OPENROUTER_FALLBACK_MODELS if m != "openrouter/free"]

    _MODEL_CATALOG_CACHE["openrouter"] = (now, catalog)
    return catalog


def _fetch_opencode_free_catalog(force_refresh: bool = False) -> list[dict]:
    ttl = _get_cache_ttl()
    now = time.monotonic()
    cached = _MODEL_CATALOG_CACHE.get("opencode")
    if not force_refresh and ttl > 0 and cached and (now - cached[0]) < ttl:
        return list(cached[1])

    catalog: list[dict] = []
    try:
        api_key = os.environ.get("OPENCODE_API_KEY", "").strip() or "public"
        data = _http_get_json(
            f"{OPENCODE_ZEN_BASE_URL}/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=8,
        )
        for item in data.get("data") or []:
            if not isinstance(item, dict):
                continue
            mid = str(item.get("id") or "").strip()
            low = mid.lower()
            if not mid or not ("free" in low or "big-pickle" in low or "grok-code" in low):
                continue
            ctx = int(item.get("context_length") or (1_000_000 if ("deepseek-v4" in low or "glm-5" in low) else 200_000))
            catalog.append({"id": mid, "context_length": ctx})
    except Exception:
        catalog = []

    if not catalog:
        catalog = [
            {"id": m, "context_length": 1_000_000 if ("deepseek-v4" in m or "glm-5" in m) else 200_000}
            for m in OPENCODE_ZEN_FALLBACK_MODELS
        ]

    _MODEL_CATALOG_CACHE["opencode"] = (now, catalog)
    return catalog


def discover_openrouter_free_models(
    max_models: int = 3,
    *,
    task_kind: str = "text",
    context_chars: int = 0,
    wants_json: bool = False,
    force_refresh: bool = False,
) -> list[str]:
    """Seleziona a runtime i migliori modelli gratuiti su OpenRouter per il task corrente."""
    override = os.environ.get("OPENROUTER_FREE_MODEL", "").strip()
    catalog = _fetch_openrouter_free_catalog(force_refresh=force_refresh)

    ranked = []
    for item in catalog:
        mid = item["id"]
        sc = _score_free_model(
            mid,
            provider="openrouter_free",
            task_kind=task_kind,
            context_length=int(item.get("context_length") or 0),
            context_chars=context_chars,
            wants_json=wants_json,
        )
        if sc > 0:
            ranked.append((sc, mid))
    ranked.sort(key=lambda x: x[0], reverse=True)

    picked = [m for _, m in ranked[:max_models]]
    if "openrouter/free" not in picked:
        picked.append("openrouter/free")

    if override:
        return [override] + [m for m in picked if m != override]
    return picked


def discover_opencode_free_models(
    max_models: int = 3,
    *,
    task_kind: str = "text",
    context_chars: int = 0,
    wants_json: bool = False,
    force_refresh: bool = False,
) -> list[str]:
    """Seleziona a runtime i migliori modelli gratuiti su OpenCode Zen per il task corrente."""
    override = os.environ.get("OPENCODE_FREE_MODEL", "").strip()
    catalog = _fetch_opencode_free_catalog(force_refresh=force_refresh)

    ranked = []
    for item in catalog:
        mid = item["id"]
        sc = _score_free_model(
            mid,
            provider="opencode_free",
            task_kind=task_kind,
            context_length=int(item.get("context_length") or 0),
            context_chars=context_chars,
            wants_json=wants_json,
        )
        if sc > 0:
            ranked.append((sc, mid))
    ranked.sort(key=lambda x: x[0], reverse=True)

    picked = [m for _, m in ranked[:max_models]]
    if override:
        clean_ov = override.split("/", 1)[1] if override.startswith("opencode/") else override
        return [clean_ov] + [m for m in picked if m != clean_ov]
    return picked


def _cfg_get(config: Any, key: str, default: Any = None) -> Any:
    if config is None:
        return default
    if isinstance(config, dict):
        return config.get(key, default)
    return getattr(config, key, default)


def _config_requires_gemini_audio_or_video(model: str, config: Any, task_kind: str) -> bool:
    """Generazione audio/sound canzoni (Lyria) o video: resta diretta su Gemini per preservare la qualità."""
    if str(task_kind or "").lower() in ("audio", "music", "song_audio", "video", "audio_gemini"):
        return True
    m_low = str(model or "").lower()
    if any(k in m_low for k in ("lyria", "veo", "music")):
        return True
    mods = _cfg_get(config, "response_modalities") or []
    for mod in mods:
        if str(mod).upper() in ("AUDIO", "VIDEO"):
            return True
    return False


def _is_image_generation_request(model: str, config: Any, task_kind: str) -> bool:
    """Identifica le richieste di generazione immagini (copertine, miniature)."""
    if str(task_kind or "").lower() in ("image", "image_gen", "cover_image", "thumbnail"):
        return True
    m_low = str(model or "").lower()
    if any(k in m_low for k in ("imagen", "-image")):
        return True
    mods = _cfg_get(config, "response_modalities") or []
    for mod in mods:
        if str(mod).upper() == "IMAGE":
            return True
    return False


def _config_requires_gemini_media(model: str, config: Any, task_kind: str) -> bool:
    """Retrocompatibilità: ora solo audio/video saltano il router OpenRouter Free."""
    return _config_requires_gemini_audio_or_video(model, config, task_kind)


def _extract_prompt_text_for_image(contents: Any) -> str:
    if isinstance(contents, str):
        return contents.strip()
    if isinstance(contents, (list, tuple)):
        parts = []
        for item in contents:
            if isinstance(item, str):
                parts.append(item.strip())
            elif isinstance(getattr(item, "text", None), str):
                parts.append(item.text.strip())
        return "\n".join(x for x in parts if x).strip()
    return str(contents or "").strip()


def _infer_image_aspect_ratio(prompt_text: str, config: Any = None) -> str:
    cfg_ar = _cfg_get(config, "aspect_ratio")
    if cfg_ar:
        return str(cfg_ar).strip()
    low = (prompt_text or "").lower()
    if "16:9" in low or "1280x720" in low or "1920x1080" in low or "thumbnail" in low or "miniatura" in low:
        return "16:9"
    if "9:16" in low or "shorts" in low or "vertical" in low:
        return "9:16"
    return "1:1"


def _detect_raster_image_mime(raw_bytes: bytes) -> str | None:
    """Verifica che i byte ricevuti siano una vera immagine raster (PNG/JPEG/WebP) e non SVG/HTML/testo."""
    if not raw_bytes or len(raw_bytes) < 256:
        return None
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "image/webp"
    return None


def _is_zero_priced_openrouter_item(item: dict) -> bool:
    mid = str(item.get("id") or "").strip()
    if not mid:
        return False
    if mid.endswith(":free"):
        return True
    pricing = item.get("pricing") or {}
    if not isinstance(pricing, dict) or not pricing:
        return False
    vals = []
    for k in ("prompt", "completion", "image", "request"):
        if k in pricing and pricing[k] is not None and str(pricing[k]).strip() != "":
            try:
                vals.append(float(pricing[k]))
            except (TypeError, ValueError):
                return False
    return bool(vals) and all(v == 0.0 for v in vals)


def _fetch_openrouter_free_image_catalog(force_refresh: bool = False) -> list[dict]:
    """
    Interroga a runtime i cataloghi immagine di OpenRouter:
      1) GET /api/v1/images/models (endpoint dedicato POST /api/v1/images)
      2) GET /api/v1/models?output_modalities=image (endpoint chat/completions con modalities=["image","text"])
    Restituisce solo modelli a costo 0 (:free).
    """
    ttl = _get_cache_ttl()
    now = time.monotonic()
    cached = _MODEL_CATALOG_CACHE.get("openrouter_image")
    if not force_refresh and ttl > 0 and cached and (now - cached[0]) < ttl:
        return list(cached[1])

    found: dict[str, dict] = {}

    # 1) Dedicated Image Models API
    try:
        data = _http_get_json(f"{OPENROUTER_BASE_URL}/images/models", timeout=8)
        for item in data.get("data") or []:
            if not isinstance(item, dict) or not _is_zero_priced_openrouter_item(item):
                continue
            mid = str(item.get("id") or "").strip()
            if "vector" in mid.lower():
                continue
            found[mid] = {"id": mid, "endpoint": "images"}
    except Exception:
        pass

    # 2) Models API filtered by output_modalities=image
    try:
        data = _http_get_json(f"{OPENROUTER_BASE_URL}/models?output_modalities=image", timeout=8)
        for item in data.get("data") or []:
            if not isinstance(item, dict) or not _is_zero_priced_openrouter_item(item):
                continue
            mid = str(item.get("id") or "").strip()
            if not mid or mid in found or "vector" in mid.lower():
                continue
            found[mid] = {"id": mid, "endpoint": "chat"}
    except Exception:
        pass

    catalog = list(found.values())
    _MODEL_CATALOG_CACHE["openrouter_image"] = (now, catalog)
    return catalog


def discover_openrouter_free_image_models(max_models: int = 3, *, force_refresh: bool = False) -> list[dict]:
    """Seleziona a runtime i migliori modelli immagine gratuiti disponibili su OpenRouter."""
    override = os.environ.get("OPENROUTER_FREE_IMAGE_MODEL", "").strip()
    catalog = _fetch_openrouter_free_image_catalog(force_refresh=force_refresh)

    def _img_score(item: dict) -> float:
        mid = str(item.get("id") or "").lower()
        sc = 50.0
        if item.get("endpoint") == "images":
            sc += 8.0
        for tok, bonus in (
            ("flux", 20.0),
            ("seedream", 18.0),
            ("gpt-image", 18.0),
            ("gemini", 16.0),
            ("imagen", 16.0),
            ("recraft", 14.0),
            ("riverflow", 12.0),
        ):
            if tok in mid:
                sc += bonus
        sc += _health_adjustment("openrouter_free_image", item["id"])
        return sc

    ranked = sorted(catalog, key=_img_score, reverse=True)[:max_models]
    if override:
        ov_entry = {"id": override, "endpoint": "images"}
        ranked = [ov_entry] + [x for x in ranked if x["id"] != override]
    return ranked


def _decode_data_uri_or_b64(raw_val: str) -> bytes | None:
    s = str(raw_val or "").strip()
    if not s:
        return None
    if s.startswith("data:") and ";base64," in s:
        s = s.split(";base64,", 1)[1]
    if s.startswith(("http://", "https://")):
        if os.environ.get("TESTING") == "1" and os.environ.get("FREE_AI_ROUTER_ALLOW_HTTP") != "1":
            raise RuntimeError(f"BLOCCATO: download immagine reale {s} durante i test unitari.")
        r = requests.get(s, timeout=30)
        r.raise_for_status()
        return r.content
    try:
        return base64.b64decode(s)
    except Exception:
        return None


def _build_gemini_compatible_image_response(
    img_bytes: bytes,
    mime_type: str,
    *,
    model_id: str,
    usage: dict | None = None,
) -> UnifiedAIResponse:
    label_model = model_id if model_id.startswith("openrouter/") else f"openrouter/{model_id}"
    u = usage or {}
    resp = UnifiedAIResponse(
        "",
        parsed=None,
        provider="openrouter_free",
        model_used=label_model,
        prompt_tokens=int(u.get("prompt_tokens") or 0),
        completion_tokens=int(u.get("completion_tokens") or 0),
        total_tokens=int(u.get("total_tokens") or 0),
    )
    part = SimpleNamespace(
        inline_data=SimpleNamespace(data=img_bytes, mime_type=mime_type),
        text=None,
    )
    resp.candidates = [SimpleNamespace(content=SimpleNamespace(parts=[part]))]
    return resp


def _call_openrouter_image_model(
    *,
    api_key: str,
    model_entry: dict,
    prompt_text: str,
    aspect_ratio: str = "1:1",
    timeout: int = 90,
) -> UnifiedAIResponse:
    model_id = str(model_entry["id"])
    endpoint = str(model_entry.get("endpoint") or "images")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/imerioSp/MusicCreation",
        "X-Title": "MusicCreation",
    }
    t0 = time.monotonic()
    try:
        img_bytes = None
        usage = {}

        if endpoint == "images":
            payload = {
                "model": model_id,
                "prompt": prompt_text,
                "aspect_ratio": aspect_ratio,
                "output_format": "png",
            }
            try:
                data = _http_post_json(f"{OPENROUTER_BASE_URL}/images", headers=headers, payload=payload, timeout=timeout)
            except Exception as exc:
                if "400" in str(exc):
                    data = _http_post_json(
                        f"{OPENROUTER_BASE_URL}/images",
                        headers=headers,
                        payload={"model": model_id, "prompt": prompt_text},
                        timeout=timeout,
                    )
                else:
                    raise
            usage = data.get("usage") or {}
            items = data.get("data") or []
            if items and isinstance(items[0], dict):
                raw_b64 = items[0].get("b64_json") or items[0].get("url") or ""
                img_bytes = _decode_data_uri_or_b64(raw_b64)
        else:
            payload = {
                "model": model_id,
                "messages": [{"role": "user", "content": prompt_text}],
                "modalities": ["image", "text"],
                "image_config": {"aspect_ratio": aspect_ratio},
            }
            try:
                data = _http_post_json(
                    f"{OPENROUTER_BASE_URL}/chat/completions", headers=headers, payload=payload, timeout=timeout
                )
            except Exception as exc:
                if "400" in str(exc):
                    payload.pop("image_config", None)
                    data = _http_post_json(
                        f"{OPENROUTER_BASE_URL}/chat/completions", headers=headers, payload=payload, timeout=timeout
                    )
                else:
                    raise
            usage = data.get("usage") or {}
            choices = data.get("choices") or []
            msg = (choices[0].get("message") or {}) if choices else {}
            for img_item in msg.get("images") or []:
                if isinstance(img_item, dict):
                    url_val = (img_item.get("image_url") or {}).get("url") or img_item.get("url") or img_item.get("b64_json") or ""
                    img_bytes = _decode_data_uri_or_b64(url_val)
                    if img_bytes:
                        break
            if not img_bytes and isinstance(msg.get("content"), list):
                for part in msg["content"]:
                    if isinstance(part, dict):
                        url_val = (part.get("image_url") or {}).get("url") or part.get("b64_json") or ""
                        img_bytes = _decode_data_uri_or_b64(url_val)
                        if img_bytes:
                            break

        mime = _detect_raster_image_mime(img_bytes or b"")
        if not img_bytes or not mime:
            raise ValueError(f"openrouter/{model_id}: nessuna immagine raster valida restituita")

        record_runtime_health("openrouter_free_image", model_id, ok=True, latency_s=time.monotonic() - t0)
        return _build_gemini_compatible_image_response(img_bytes, mime, model_id=model_id, usage=usage)
    except Exception:
        record_runtime_health("openrouter_free_image", model_id, ok=False, latency_s=time.monotonic() - t0)
        raise


def generate_image_with_openrouter_free_fallback(
    gemini_call_fn,
    *,
    contents: Any = "",
    config: Any = None,
) -> tuple[Any, str]:
    """
    Generazione immagini con priorità ai modelli gratuiti OpenRouter (:free)
    e fallback automatico su Gemini IMAGE_MODEL se nessun modello free è disponibile o fallisce.
    """
    or_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    prompt_text = _extract_prompt_text_for_image(contents)
    if or_key and prompt_text:
        candidates = discover_openrouter_free_image_models(max_models=3)
        aspect_ratio = _infer_image_aspect_ratio(prompt_text, config=config)
        errors = []
        for entry in candidates:
            try:
                resp = _call_openrouter_image_model(
                    api_key=or_key,
                    model_entry=entry,
                    prompt_text=prompt_text,
                    aspect_ratio=aspect_ratio,
                )
                print(f"🖼️ [Free AI Router] Immagine generata via OpenRouter Free ({resp.model_used}, €0.00)")
                return resp, resp.model_used
            except Exception as exc:
                errors.append(f"{entry['id']}: {str(exc)[:100]}")
        if errors:
            print(f"🟡 [Free AI Router] Immagine OpenRouter Free fallita ({'; '.join(errors[:2])}), fallback su Gemini...")
        else:
            print("🟡 [Free AI Router] Nessun modello immagine :free attivo ora su OpenRouter, fallback su Gemini...")
    return gemini_call_fn()



def _serialize_contents_to_openai_user_content(contents: Any) -> tuple[bool, Any]:
    """Converte `contents` stile google.genai nel formato OpenAI Chat Completions."""
    if isinstance(contents, str):
        return True, contents
    if not isinstance(contents, (list, tuple)):
        return True, str(contents)

    parts_out = []
    has_media = False
    for item in contents:
        if isinstance(item, str):
            parts_out.append({"type": "text", "text": item})
            continue
        if hasattr(item, "save") and hasattr(item, "convert"):
            try:
                buf = io.BytesIO()
                item.convert("RGB").save(buf, format="JPEG", quality=85)
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                parts_out.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
                has_media = True
                continue
            except Exception:
                return False, None
        inline = getattr(item, "inline_data", None)
        if inline is not None:
            mime = str(getattr(inline, "mime_type", "") or "").lower()
            raw_bytes = getattr(inline, "data", None)
            if mime.startswith("image/") and isinstance(raw_bytes, (bytes, bytearray)):
                b64 = base64.b64encode(raw_bytes).decode("ascii")
                parts_out.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
                has_media = True
                continue
            return False, None
        txt_attr = getattr(item, "text", None)
        if isinstance(txt_attr, str):
            parts_out.append({"type": "text", "text": txt_attr})
            continue
        return False, None

    if not parts_out:
        return True, ""
    if not has_media:
        return True, "\n\n".join(p["text"] for p in parts_out)
    return True, parts_out


def _clean_model_text(raw_text: str) -> str:
    return _THINK_TAG_RE.sub("", str(raw_text or "")).strip()


def _extract_json_string(raw_text: str) -> str:
    txt = _clean_model_text(raw_text)
    txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\s*```$", "", txt)
    txt = txt.strip()
    if txt.startswith(("{", "[")):
        return txt
    m = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", txt)
    return m.group(1).strip() if m else txt


def _validate_structured_output(raw_text: str, response_schema: Any, response_mime_type: str = "") -> tuple[str, Any]:
    cleaned = _clean_model_text(raw_text)
    if response_schema is not None:
        json_str = _extract_json_string(cleaned)
        if hasattr(response_schema, "model_validate_json"):
            parsed = response_schema.model_validate_json(json_str)
            return json_str, parsed
        parsed_obj = json.loads(json_str)
        return json_str, parsed_obj
    if str(response_mime_type or "").lower() == "application/json":
        json_str = _extract_json_string(cleaned)
        json.loads(json_str)
        return json_str, None
    return cleaned, None



def _lookup_cached_context_length(provider_name: str, model_id: str) -> int:
    key = "openrouter" if provider_name == "openrouter_free" else "opencode"
    cached = _MODEL_CATALOG_CACHE.get(key)
    if not cached:
        return 0
    for item in cached[1]:
        if isinstance(item, dict) and item.get("id") == model_id:
            return int(item.get("context_length") or 0)
    return 0


def _call_openai_compatible(
    *,
    provider_name: str,
    base_url: str,
    api_key: str,
    model_id: str,
    user_content: Any,
    config: Any = None,
    task_kind: str = "text",
    min_text_chars: int = 0,
    timeout: int = 75,
) -> UnifiedAIResponse:
    sys_parts = []
    sys_instr = _cfg_get(config, "system_instruction")
    if sys_instr:
        sys_parts.append(str(sys_instr).strip())

    response_schema = _cfg_get(config, "response_schema")
    response_mime = str(_cfg_get(config, "response_mime_type") or "")
    wants_json = (response_schema is not None) or (response_mime.lower() == "application/json")

    if response_schema is not None and hasattr(response_schema, "model_json_schema"):
        schema_json = json.dumps(response_schema.model_json_schema(), ensure_ascii=False)
        sys_parts.append(
            "RISPONDI ESCLUSIVAMENTE CON UN OGGETTO JSON VALIDO (zero testo prima/dopo, zero markdown) "
            f"conforme esattamente a questo JSON Schema:\n{schema_json}"
        )
    elif wants_json:
        sys_parts.append("RISPONDI ESCLUSIVAMENTE CON JSON VALIDO, senza testo introduttivo né markdown.")

    temp_raw = _cfg_get(config, "temperature")
    temp_val = float(temp_raw) if temp_raw is not None else None
    adapted = prompt_adapter.adapt_api_prompt(
        model_id,
        system_instruction="\n\n".join(sys_parts),
        user_content=user_content,
        wants_json=wants_json,
        task_kind=task_kind,
        provider=provider_name,
        context_length=_lookup_cached_context_length(provider_name, model_id),
        temperature=temp_val,
    )

    messages = []
    if adapted["system_instruction"]:
        messages.append({"role": "system", "content": adapted["system_instruction"]})
    messages.append({"role": "user", "content": adapted["user_content"]})

    payload: dict[str, Any] = {
        "model": model_id,
        "messages": messages,
    }
    if adapted["temperature"] is not None:
        payload["temperature"] = float(adapted["temperature"])
    max_tok = _cfg_get(config, "max_output_tokens")
    if max_tok is not None:
        payload["max_tokens"] = int(max_tok)
    if wants_json:
        payload["response_format"] = {"type": "json_object"}

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if provider_name == "openrouter_free":
        headers["HTTP-Referer"] = "https://github.com/imerioSp/MusicCreation"
        headers["X-Title"] = "MusicCreation"

    url = f"{base_url.rstrip('/')}/chat/completions"
    t0 = time.monotonic()
    try:
        try:
            data = _http_post_json(url, headers=headers, payload=payload, timeout=timeout)
        except Exception as exc:
            if wants_json and "response_format" in payload and "400" in str(exc):
                payload.pop("response_format", None)
                data = _http_post_json(url, headers=headers, payload=payload, timeout=timeout)
            else:
                raise

        choices = data.get("choices") or []
        if not choices:
            raise ValueError(f"{provider_name}/{model_id}: risposta vuota (0 choices)")
        msg = choices[0].get("message") or {}
        content = msg.get("content")
        if isinstance(content, list):
            content = "\n".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
        raw_text = str(content or "").strip()
        if not raw_text:
            raise ValueError(f"{provider_name}/{model_id}: contenuto testuale vuoto")

        final_text, parsed = _validate_structured_output(raw_text, response_schema, response_mime)
        if min_text_chars > 0 and len(final_text.strip()) < min_text_chars:
            raise ValueError(f"{provider_name}/{model_id}: output troppo corto ({len(final_text.strip())} < {min_text_chars})")

        record_runtime_health(provider_name, model_id, ok=True, latency_s=time.monotonic() - t0)
    except Exception:
        record_runtime_health(provider_name, model_id, ok=False, latency_s=time.monotonic() - t0)
        raise

    usage = data.get("usage") or {}
    label_model = model_id if "/" in model_id else f"opencode/{model_id}"
    if provider_name == "openrouter_free" and not label_model.startswith("openrouter/"):
        label_model = f"openrouter/{model_id}"

    return UnifiedAIResponse(
        final_text,
        parsed=parsed,
        provider=provider_name,
        model_used=label_model,
        prompt_tokens=int(usage.get("prompt_tokens") or 0),
        completion_tokens=int(usage.get("completion_tokens") or 0),
        total_tokens=int(usage.get("total_tokens") or 0),
    )


def generate_with_free_cascade(
    gemini_call_fn,
    *,
    model: str = "",
    contents: Any = "",
    config: Any = None,
    task_kind: str = "text",
    prefer_free: bool = True,
    min_text_chars: int = 0,
) -> tuple[Any, str]:
    """
    Sceglie dinamicamente il miglior modello gratuito a ogni esecuzione:
      - task_kind in CODE_REVIEW_TASK_KINDS -> OpenCode Free -> OpenRouter Free -> Gemini
      - tutto il resto                      -> OpenRouter Free -> OpenCode Free -> Gemini
      - audio/sound canzoni e copertine     -> Gemini diretto
    """
    force_song_gemini = (
        task_kind in ("song_lyrics", "song_creation")
        and os.environ.get("SONG_WRITING_FORCE_GEMINI", "0").strip().lower() in ("1", "true", "yes")
    )
    if (
        not prefer_free
        or force_song_gemini
        or not is_free_router_enabled()
        or _config_requires_gemini_audio_or_video(model, config, task_kind)
    ):
        resp, used = gemini_call_fn()
        return resp, used

    if _is_image_generation_request(model, config, task_kind):
        return generate_image_with_openrouter_free_fallback(
            gemini_call_fn,
            contents=contents,
            config=config,
        )

    supported, user_content = _serialize_contents_to_openai_user_content(contents)
    if not supported:
        return gemini_call_fn()

    ctx_chars = len(user_content) if isinstance(user_content, str) else len(json.dumps(user_content, ensure_ascii=False))
    wants_json = (_cfg_get(config, "response_schema") is not None) or (
        str(_cfg_get(config, "response_mime_type") or "").lower() == "application/json"
    )

    errors: list[str] = []
    for provider in get_provider_priority(task_kind):
        if provider == "openrouter_free":
            or_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
            if not or_key:
                continue
            or_models = discover_openrouter_free_models(
                max_models=3,
                task_kind=task_kind,
                context_chars=ctx_chars,
                wants_json=wants_json,
            )
            for or_model in or_models:
                try:
                    resp = _call_openai_compatible(
                        provider_name="openrouter_free",
                        base_url=OPENROUTER_BASE_URL,
                        api_key=or_key,
                        model_id=or_model,
                        user_content=user_content,
                        config=config,
                        task_kind=task_kind,
                        min_text_chars=min_text_chars,
                    )
                    print(f"🟢 [Free AI Router] Completato via OpenRouter Free ({resp.model_used}, €0.00)")
                    return resp, resp.model_used
                except Exception as exc:
                    errors.append(f"openrouter/{or_model}: {str(exc)[:110]}")

        elif provider == "opencode_free":
            oc_key = os.environ.get("OPENCODE_API_KEY", "").strip()
            allow_public_oc = os.environ.get("OPENCODE_ZEN_ALLOW_PUBLIC", "1").strip().lower() not in ("0", "false", "no")
            if not (oc_key or allow_public_oc):
                continue
            effective_oc_key = oc_key or "public"
            oc_models = discover_opencode_free_models(
                max_models=3,
                task_kind=task_kind,
                context_chars=ctx_chars,
                wants_json=wants_json,
            )
            for oc_model in oc_models:
                try:
                    resp = _call_openai_compatible(
                        provider_name="opencode_free",
                        base_url=OPENCODE_ZEN_BASE_URL,
                        api_key=effective_oc_key,
                        model_id=oc_model,
                        user_content=user_content,
                        config=config,
                        task_kind=task_kind,
                        min_text_chars=min_text_chars,
                    )
                    print(f"🔵 [Free AI Router] Completato via OpenCode Zen Free ({resp.model_used}, €0.00)")
                    return resp, resp.model_used
                except Exception as exc:
                    errors.append(f"opencode/{oc_model}: {str(exc)[:110]}")

    if errors:
        print(f"🟡 [Free AI Router] Modelli free non riusciti ({'; '.join(errors[:2])}), passo a Gemini...")
    return gemini_call_fn()
