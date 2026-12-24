"""Routing dei modelli AI gratuiti con fallback."""

import base64
import io
import json
import os
import random
import re
import time
import uuid
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlparse

import requests

import ai_quality_tracker
import prompt_adapter

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENCODE_ZEN_BASE_URL = "https://opencode.ai/zen/v1"
OPENCODE_GO_BASE_URL = "https://opencode.ai/zen/go/v1"
META_MUSE_BASE_URL = "https://api.meta.ai/v1"
META_MUSE_DEFAULT_MODEL = "muse-ember-1.1"
META_MUSE_DEFAULT_IMAGE_MODEL = "muse-image-1.0"
_META_VALID_REASONING_EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")

CLOUDFLARE_AI_BASE_URL_TEMPLATE = "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1"
CLOUDFLARE_IMAGE_DEFAULT_MODEL = "@cf/black-forest-labs/flux-1-schnell"
CLOUDFLARE_AI_ALLOWED_HOST = "api.cloudflare.com"
CLOUDFLARE_IMAGE_MAX_BYTES = 30 * 1024 * 1024
_CLOUDFLARE_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9@][A-Za-z0-9@._:/-]*$")


MAX_REMOTE_IMAGE_BYTES = 20 * 1024 * 1024


def _read_capped(response, limit: int) -> bytes:
    """Legge il corpo di una risposta in streaming rifiutando contenuti oltre ``limit``."""
    buffer = bytearray()
    for chunk in response.iter_content(chunk_size=65536):
        buffer.extend(chunk)
        if len(buffer) > limit:
            raise RuntimeError("Immagine remota troppo grande: download interrotto.")
    return bytes(buffer)


def _referer_url() -> str:
    """Referer OpenRouter derivato dal repo che esegue il codice (mai quello di terzi)."""
    repo = str(os.environ.get("GITHUB_REPOSITORY") or "").strip()
    return f"https://github.com/{repo}" if repo else "http://localhost"


def get_meta_muse_api_key() -> str:
    return (
        os.environ.get("META_MUSE_API_KEY", "").strip()
        or os.environ.get("META_API_KEY", "").strip()
        or os.environ.get("MODEL_API_KEY", "").strip()
    )


def is_meta_muse_enabled() -> bool:
    flag = os.environ.get("META_MUSE_ENABLED", "0").strip().lower()
    if flag not in ("1", "true", "yes", "on"):
        return False
    key = get_meta_muse_api_key()
    return bool(key and key != "test-key-no-ai-calls")


def is_meta_muse_image_enabled() -> bool:
    if not is_meta_muse_enabled():
        return False
    flag = os.environ.get("META_MUSE_IMAGE_ENABLED", "0").strip().lower()
    return flag in ("1", "true", "yes", "on")


def get_meta_muse_base_url() -> str:
    return (os.environ.get("META_MUSE_BASE_URL", META_MUSE_BASE_URL).strip() or META_MUSE_BASE_URL).rstrip("/")


def get_meta_muse_model() -> str:
    return os.environ.get("META_MUSE_MODEL", META_MUSE_DEFAULT_MODEL).strip() or META_MUSE_DEFAULT_MODEL


def get_meta_muse_image_model() -> str:
    return os.environ.get("META_MUSE_IMAGE_MODEL", META_MUSE_DEFAULT_IMAGE_MODEL).strip() or META_MUSE_DEFAULT_IMAGE_MODEL


def get_meta_muse_reasoning_effort(task_kind: str = "text") -> str:
    override = os.environ.get("META_MUSE_REASONING_EFFORT", "").strip().lower()
    if override in _META_VALID_REASONING_EFFORTS:
        return override
    norm_tk = str(task_kind or "text").strip().lower()
    if norm_tk in TRIAGE_TASK_KINDS:
        return "low"
    return "medium"


def get_cloudflare_api_token() -> str:
    return (
        os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
        or os.environ.get("CLOUDFLARE_API_KEY", "").strip()
        or os.environ.get("CF_API_TOKEN", "").strip()
    )


def get_cloudflare_account_id() -> str:
    return (
        os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
        or os.environ.get("CF_ACCOUNT_ID", "").strip()
    )


def _is_allowed_cloudflare_base_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    return (
        parsed.scheme == "https"
        and parsed.hostname == CLOUDFLARE_AI_ALLOWED_HOST
        and not parsed.username
        and not parsed.password
        and not parsed.query
        and not parsed.fragment
    )


def get_cloudflare_ai_base_url() -> str:
    explicit = os.environ.get("CLOUDFLARE_AI_BASE_URL", "").strip().rstrip("/")
    if explicit:
        return explicit if _is_allowed_cloudflare_base_url(explicit) else ""
    account_id = get_cloudflare_account_id()
    if account_id:
        return CLOUDFLARE_AI_BASE_URL_TEMPLATE.format(account_id=account_id)
    return ""


def _validate_cloudflare_model_id(model_id: str) -> str:
    clean = str(model_id or "").strip()
    if not clean or ".." in clean or "\\" in clean or "//" in clean or not _CLOUDFLARE_MODEL_ID_RE.match(clean):
        raise ValueError(f"Model ID Cloudflare non valido: {clean[:80]!r}")
    return clean


def get_cloudflare_image_model() -> str:
    return os.environ.get("CLOUDFLARE_IMAGE_MODEL", "").strip() or CLOUDFLARE_IMAGE_DEFAULT_MODEL


def is_cloudflare_image_enabled() -> bool:
    flag = os.environ.get("CLOUDFLARE_IMAGE_ENABLED", "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return False
    return bool(get_cloudflare_api_token() and get_cloudflare_ai_base_url())


OPENCODE_GO_FALLBACK_MODELS = [
    "glm-5.3-flash",
    "kimi-k2.7-code",
    "deepseek-v4.1-flash",
    "qwen3.8-flash",
    "kimi-k3",
    "deepseek-v4-pro",
]

OPENCODE_GO_ANTHROPIC_ONLY_PREFIXES = (
    "claude-",
    "minimax-",
    "qwen3.7-",
    "qwen3.6-",
    "qwen3.5-",
)

OPENCODE_CHEAP_PAID_MODELS = [
    "gpt-6-luna",
    "claude-haiku-5.5",
    "glm-5.3-flash",
    "qwen3.8-flash",
    "deepseek-v4.1-flash",
    "minimax-m3",
]

_OPENCODE_SESSION_ID = ""


def _get_opencode_session_id() -> str:
    global _OPENCODE_SESSION_ID
    explicit = os.environ.get("OPENCODE_SESSION_ID", "").strip()
    if explicit:
        return explicit
    if not _OPENCODE_SESSION_ID:
        _OPENCODE_SESSION_ID = f"musiccreation-{uuid.uuid4().hex[:12]}"
    return _OPENCODE_SESSION_ID


def _is_go_openai_compatible(model_id: str) -> bool:
    low = str(model_id or "").strip().lower()
    if not low or low.startswith(OPENCODE_GO_ANTHROPIC_ONLY_PREFIXES):
        return False
    return not any(tok in low for tok in ("embed", "whisper", "tts", "audio", "imagen", "flux"))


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

TRIAGE_TASK_KINDS = {
    "triage",
    "classification",
    "extraction",
    "comments_triage",
    "crm_triage",
    "gmail_triage",
}

CREATIVE_SEO_TASK_KINDS = {
    "song_lyrics",
    "creative",
    "ideas",
    "seo_audit",
    "yt_audit",
}

_FAST_TRIAGE_MODEL_TOKENS = (
    ("deepseek-v4.1-flash", 32),
    ("glm-5.3-flash", 30),
    ("nemotron-3.5-lightning", 26),
    ("ernie-5.5-flash", 24),
    ("gemma-4-26b", 20),
    ("flash", 14),
    ("deepseek", 12),
    ("glm", 10),
)

_CREATIVE_SEO_MODEL_TOKENS = (
    ("nemotron-3-ultra", 32),
    ("deepseek-v4", 28),
    ("qwen3", 26),
    ("ernie-5.5", 25),
    ("glm-5", 24),
    ("gemma-4-31b", 23),
    ("llama-3.3-70b", 20),
    ("deepseek", 18),
    ("qwen", 16),
)

CODE_REVIEW_TASK_KINDS = {
    "code_review",
    "pr_review",
    "conflict_resolution",
    "code",
    "code_fix",
    "code_optimization",
}

IMAGE_TASK_KINDS = {"image", "image_gen", "cover_art", "thumbnail"}
MUSIC_TASK_KINDS = {"audio", "music", "song_audio"}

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
)
# Esclude modelli piccoli per numero parametri, senza falsi positivi tipo "a4b".
_EXCLUDE_SIZE_RE = re.compile(r"(?<![a-z0-9])(?:1\.7b|1b|3b|4b)(?![a-z0-9])", re.I)

_IMAGE_QUALITY_TOKENS = (
    ("flux-2", 26),
    ("flux", 22),
    ("seedream", 22),
    ("imagen", 22),
    ("gpt-image", 22),
    ("recraft", 20),
    ("gemini", 20),
    ("riverflow", 18),
    ("ideogram", 18),
    ("sdxl", 14),
    ("stable-diffusion", 12),
)

_MUSIC_CAPABLE_TOKENS = (
    "music",
    "lyria",
    "suno",
    "udio",
    "ace-step",
    "musicgen",
    "song",
    "audio-gen",
)

_SPEECH_ONLY_TOKENS = ("tts", "whisper", "speech", "transcribe", "voice", "asr")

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

_MODEL_CATALOG_CACHE: dict[str, tuple[float, list[dict]]] = {}
_RUNTIME_HEALTH: dict[str, dict[str, Any]] = {}
_PROVIDER_CIRCUIT: dict[str, dict[str, Any]] = {}
_COOLDOWN_SEC = 600.0


def _env_int(name: str, default: int, *, min_val: int = 1) -> int:
    try:
        return max(min_val, int(os.environ.get(name, str(default))))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float, *, min_val: float = 0.0) -> float:
    try:
        return max(min_val, float(os.environ.get(name, str(default))))
    except (TypeError, ValueError):
        return default


def clear_provider_circuits() -> None:
    _PROVIDER_CIRCUIT.clear()


def _provider_breaker_enabled() -> bool:
    return (
        os.environ.get("TESTING", "").strip() != "1"
        or os.environ.get("FREE_AI_BREAKER_IN_TEST", "").strip() == "1"
    )


def _is_provider_circuit_open(provider: str) -> bool:
    if not _provider_breaker_enabled():
        return False
    rec = _PROVIDER_CIRCUIT.get(provider)
    if not rec:
        return False
    open_until = float(rec.get("open_until") or 0.0)
    if open_until > time.monotonic():
        return True
    if open_until > 0.0:
        _PROVIDER_CIRCUIT.pop(provider, None)
    return False


def _record_provider_circuit(provider: str, *, ok: bool, error_msg: str = "") -> None:
    if not _provider_breaker_enabled():
        return
    if ok:
        _PROVIDER_CIRCUIT.pop(provider, None)
        return

    now = time.monotonic()
    cooldown = _env_float("FREE_AI_CIRCUIT_COOLDOWN_SEC", 180.0, min_val=1.0)
    threshold = _env_int("FREE_AI_CIRCUIT_THRESHOLD", 2, min_val=1)
    low = str(error_msg or "").lower()

    hard_tokens = ("401", "403", "free-models-per-min", "free-models-per-day", "missingsessionid")
    transient_tokens = ("429", "500", "502", "503", "504", "timeout", "timed out", "unavailable", "rate limit", "overloaded", "connection")

    rec = _PROVIDER_CIRCUIT.setdefault(provider, {"consecutive_errors": 0, "open_until": 0.0})
    if any(tok in low for tok in hard_tokens):
        rec["consecutive_errors"] = threshold
        rec["open_until"] = now + cooldown
    elif any(tok in low for tok in transient_tokens):
        rec["consecutive_errors"] = int(rec.get("consecutive_errors") or 0) + 1
        if rec["consecutive_errors"] >= threshold:
            rec["open_until"] = now + cooldown
_THINK_TAG_RE = re.compile(r"<think>[\s\S]*?</think>\s*", re.IGNORECASE)
_DATA_URI_RE = re.compile(r"data:([a-zA-Z0-9.+/-]+);base64,([A-Za-z0-9+/=\s]+)")


class UnifiedAIResponse:
    """Risposta compatibile con google.genai (text, parsed, candidates/parts inline_data, usage_metadata)."""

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
        media_bytes: bytes | None = None,
        media_mime_type: str = "",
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
        if media_bytes is not None:
            part = SimpleNamespace(
                inline_data=SimpleNamespace(mime_type=media_mime_type or "application/octet-stream", data=media_bytes),
                text=self.text,
            )
            self.parts = [part]
            self.candidates = [SimpleNamespace(content=SimpleNamespace(parts=[part]))]
        else:
            self.parts = []
            self.candidates = []


def is_free_router_enabled() -> bool:
    explicit = os.environ.get("FREE_AI_ROUTER_ENABLED", "").strip().lower()
    if explicit in ("1", "true", "yes", "on"):
        return True
    if explicit in ("0", "false", "no", "off"):
        return False
    return os.environ.get("TESTING", "").strip() != "1"


def get_provider_priority(task_kind: str = "text") -> list[str]:
    t = str(task_kind or "").strip().lower()
    if t in CODE_REVIEW_TASK_KINDS:
        return ["opencode_free", "opencode_cheap", "openrouter_free"]
    if t in IMAGE_TASK_KINDS or t in MUSIC_TASK_KINDS:
        return ["openrouter_free"]
    return ["openrouter_free", "opencode_free", "opencode_cheap"]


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
        return 2.0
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
    if any(tok in low for tok in _EXCLUDE_MODEL_TOKENS) or _EXCLUDE_SIZE_RE.search(low):
        return -100.0
    if wants_json and ai_quality_tracker.is_model_schema_banned(provider, model_id, task_kind):
        return -100.0
    score = 50.0
    norm_tk = str(task_kind or "text").strip().lower()
    is_code = norm_tk in CODE_REVIEW_TASK_KINDS
    if is_code:
        token_weights = _CODE_MODEL_TOKENS
    elif norm_tk in TRIAGE_TASK_KINDS:
        token_weights = _FAST_TRIAGE_MODEL_TOKENS
    elif norm_tk in CREATIVE_SEO_TASK_KINDS:
        token_weights = _CREATIVE_SEO_MODEL_TOKENS
    else:
        token_weights = _GENERAL_MODEL_TOKENS
    for tok, bonus in token_weights:
        if tok in low:
            score += bonus

    if wants_json and any(tok in low for tok in ("deepseek", "nemotron", "glm", "qwen", "ernie", "gemma-4")):
        score += 5.0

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
    score += ai_quality_tracker.get_model_quality_adjustment(provider, model_id, task_kind)
    return round(score, 2)


def _get_cache_ttl() -> float:
    try:
        return max(0.0, float(os.environ.get("FREE_AI_DISCOVERY_TTL_SEC", "120")))
    except ValueError:
        return 120.0


def _is_zero_cost_openrouter_item(item: dict) -> bool:
    mid = str(item.get("id") or "").strip()
    if mid.endswith(":free"):
        return True
    pricing = item.get("pricing") or {}
    if not isinstance(pricing, dict) or not pricing:
        return False
    checked = False
    for key in ("prompt", "completion", "image", "audio", "request"):
        if key in pricing and pricing[key] is not None and str(pricing[key]).strip() != "":
            checked = True
            try:
                if float(pricing[key]) != 0.0:
                    return False
            except (TypeError, ValueError):
                return False
    return checked


def _fetch_openrouter_free_catalog(force_refresh: bool = False) -> list[dict]:
    ttl = _get_cache_ttl()
    now = time.monotonic()
    cached = _MODEL_CATALOG_CACHE.get("openrouter")
    if not force_refresh and ttl > 0 and cached and (now - cached[0]) < ttl:
        return list(cached[1])

    catalog: list[dict] = []
    fetched_ok = False
    try:
        data = _http_get_json(f"{OPENROUTER_BASE_URL}/models", timeout=8)
        for item in data.get("data") or []:
            if not isinstance(item, dict):
                continue
            mid = str(item.get("id") or "").strip()
            if not mid or mid == "openrouter/free":
                continue
            if not _is_zero_cost_openrouter_item(item):
                continue
            arch = item.get("architecture") if isinstance(item.get("architecture"), dict) else {}
            out_mods = [str(m).lower() for m in (arch.get("output_modalities") or ["text"])]
            catalog.append({
                "id": mid,
                "context_length": int(item.get("context_length") or 0),
                "output_modalities": out_mods,
            })
        if catalog:
            fetched_ok = True
    except Exception as e:
        print(f"[free_ai_router] fetch OpenRouter fallito: {e}")
        catalog = []

    if not catalog:
        catalog = [
            {"id": m, "context_length": 128_000, "output_modalities": ["text"]}
            for m in OPENROUTER_FALLBACK_MODELS
            if m != "openrouter/free"
        ]

    # Non cachare il fallback quando il fetch fallisce: riprova al prossimo giro.
    if fetched_ok:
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
            if not mid or "gemini" in low or low.startswith("google/") or not ("free" in low or "big-pickle" in low or "grok-code" in low):
                continue
            ctx = int(item.get("context_length") or (1_000_000 if ("deepseek-v4" in low or "glm-5" in low) else 200_000))
            catalog.append({"id": mid, "context_length": ctx, "output_modalities": ["text"]})
    except Exception:
        catalog = []

    if not catalog:
        catalog = [
            {
                "id": m,
                "context_length": 1_000_000 if ("deepseek-v4" in m or "glm-5" in m) else 200_000,
                "output_modalities": ["text"],
            }
            for m in OPENCODE_ZEN_FALLBACK_MODELS
        ]

    _MODEL_CATALOG_CACHE["opencode"] = (now, catalog)
    return catalog


def _apply_exploit_explore_ordering(
    ranked: list[tuple[float, str]],
    *,
    provider: str,
    task_kind: str,
    max_models: int,
    explore_prob: float | None = None,
    rng=None,
    history_file=None,
) -> list[str]:
    """
    Strategia 85/15 (Exploitation/Exploration):
    - 85%: privilegia il miglior modello :free con storico avg_quality >= 80 (runs >= 2).
    - 15%: promuove in testa un candidato nuovo/poco testato (runs < 2) per esplorazione.
    """
    if not ranked:
        return []
    ordered_ids = [m for _, m in ranked]
    if explore_prob is None:
        env_p = os.environ.get("FREE_AI_EXPLORE_PROB", "").strip()
        if env_p:
            try:
                eff_prob = max(0.0, min(1.0, float(env_p)))
            except ValueError:
                eff_prob = 0.15
        else:
            eff_prob = 0.0 if os.environ.get("TESTING", "").strip() == "1" else 0.15
    else:
        eff_prob = max(0.0, min(1.0, float(explore_prob)))

    proven_top: list[tuple[float, float, str]] = []
    untested: list[tuple[float, str]] = []

    for sc, mid in ranked:
        st = ai_quality_tracker.get_model_quality_stats(provider, mid, task_kind, history_file=history_file)
        runs = int((st or {}).get("runs") or 0)
        avg_q = float((st or {}).get("avg_quality") or 0.0) if st else 0.0
        if runs >= 2 and avg_q >= 80.0:
            proven_top.append((avg_q, sc, mid))
        elif runs < 2:
            untested.append((sc, mid))

    roll = (rng.random() if rng is not None else random.random())
    if eff_prob > 0.0 and untested and roll < eff_prob:
        # 15% Exploration: promuove il miglior candidato non ancora consolidato
        explorer = untested[0][1]
        picked = [explorer] + [m for m in ordered_ids if m != explorer]
        return picked[:max_models]

    if proven_top:
        # 85% Exploitation: miglior modello con avg_quality >= 80 in testa
        proven_top.sort(key=lambda x: (x[0], x[1]), reverse=True)
        champ = proven_top[0][2]
        picked = [champ] + [m for m in ordered_ids if m != champ]
        return picked[:max_models]

    return ordered_ids[:max_models]


def discover_openrouter_free_models(
    max_models: int = 3,
    *,
    task_kind: str = "text",
    context_chars: int = 0,
    wants_json: bool = False,
    force_refresh: bool = False,
) -> list[str]:
    override = os.environ.get("OPENROUTER_FREE_MODEL", "").strip()
    catalog = _fetch_openrouter_free_catalog(force_refresh=force_refresh)

    ranked = []
    for item in catalog:
        mid = item["id"]
        out_mods = item.get("output_modalities") or ["text"]
        if "text" not in out_mods and out_mods != []:
            continue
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

    picked = _apply_exploit_explore_ordering(
        ranked, provider="openrouter_free", task_kind=task_kind, max_models=max_models
    )
    if "openrouter/free" not in picked:
        picked.append("openrouter/free")

    if override:
        return [override] + [m for m in picked if m != override]
    return picked


def discover_openrouter_free_media_models(
    media_kind: str,
    *,
    max_models: int = 2,
    force_refresh: bool = False,
) -> list[str]:
    if media_kind == "image_gen":
        override = os.environ.get("OPENROUTER_FREE_IMAGE_MODEL", "").strip()
    else:
        override = os.environ.get("OPENROUTER_FREE_MUSIC_MODEL", "").strip()

    catalog = _fetch_openrouter_free_catalog(force_refresh=force_refresh)
    ranked: list[tuple[float, str]] = []

    for item in catalog:
        mid = str(item.get("id") or "").strip()
        low = mid.lower()
        out_mods = [str(m).lower() for m in (item.get("output_modalities") or [])]

        if media_kind == "image_gen":
            if "image" not in out_mods:
                continue
            score = 55.0
            for tok, bonus in _IMAGE_QUALITY_TOKENS:
                if tok in low:
                    score += bonus
        else:
            if "audio" not in out_mods:
                continue
            if any(tok in low for tok in _SPEECH_ONLY_TOKENS):
                continue
            if not any(tok in low for tok in _MUSIC_CAPABLE_TOKENS):
                continue
            score = 60.0

        score += _health_adjustment("openrouter_free", mid)
        score += ai_quality_tracker.get_model_quality_adjustment("openrouter_free", mid, media_kind)
        if score >= 45.0:
            ranked.append((score, mid))

    ranked.sort(key=lambda x: x[0], reverse=True)
    picked = [m for _, m in ranked[:max_models]]
    if override:
        return [override] + [m for m in picked if m != override]
    return picked


def discover_openrouter_free_image_models(
    max_models: int = 2,
    *,
    force_refresh: bool = False,
) -> list[dict]:
    """Wrapper retrocompatibile per la discovery di modelli immagine free su OpenRouter."""
    models = discover_openrouter_free_media_models("image_gen", max_models=max_models, force_refresh=force_refresh)
    return [{"id": m, "endpoint": "chat"} for m in models]


def discover_opencode_free_models(
    max_models: int = 3,
    *,
    task_kind: str = "text",
    context_chars: int = 0,
    wants_json: bool = False,
    force_refresh: bool = False,
) -> list[str]:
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

    picked = _apply_exploit_explore_ordering(
        ranked, provider="opencode_free", task_kind=task_kind, max_models=max_models
    )
    if override:
        clean_ov = override.split("/", 1)[1] if override.startswith("opencode/") else override
        return [clean_ov] + [m for m in picked if m != clean_ov]
    return picked


def _fetch_opencode_go_catalog(force_refresh: bool = False) -> list[dict]:
    ttl = _get_cache_ttl()
    now = time.monotonic()
    cached = _MODEL_CATALOG_CACHE.get("opencode_go")
    if not force_refresh and ttl > 0 and cached and (now - cached[0]) < ttl:
        return list(cached[1])

    catalog: list[dict] = []
    api_key = os.environ.get("OPENCODE_API_KEY", "").strip()
    if api_key and api_key != "test-key-no-ai-calls":
        try:
            ua = os.environ.get("OPENCODE_USER_AGENT", "MusicCreation/1.0").strip() or "MusicCreation/1.0"
            data = _http_get_json(
                f"{OPENCODE_GO_BASE_URL}/models",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "User-Agent": ua,
                },
                timeout=8,
            )
            for item in data.get("data") or []:
                if not isinstance(item, dict):
                    continue
                mid = str(item.get("id") or "").strip()
                if mid.startswith(("opencode-go/", "opencode/")):
                    mid = mid.split("/", 1)[1]
                if not mid or not _is_go_openai_compatible(mid):
                    continue
                low = mid.lower()
                ctx = int(item.get("context_length") or (1_000_000 if ("deepseek-v4" in low or "glm-5" in low) else 200_000))
                catalog.append({"id": mid, "context_length": ctx, "output_modalities": ["text"]})
        except Exception:
            catalog = []

    if not catalog:
        catalog = [
            {
                "id": m,
                "context_length": 1_000_000 if ("deepseek-v4" in m or "glm-5" in m) else 200_000,
                "output_modalities": ["text"],
            }
            for m in OPENCODE_GO_FALLBACK_MODELS
        ]

    _MODEL_CATALOG_CACHE["opencode_go"] = (now, catalog)
    return catalog


def discover_opencode_go_models(
    max_models: int = 4,
    *,
    task_kind: str = "text",
    context_chars: int = 0,
    wants_json: bool = False,
    force_refresh: bool = False,
) -> list[str]:
    override = os.environ.get("OPENCODE_GO_MODEL", "").strip()
    catalog = _fetch_opencode_go_catalog(force_refresh=force_refresh)
    ranked = []
    for item in catalog:
        mid = item["id"]
        if not _is_go_openai_compatible(mid):
            continue
        sc = _score_free_model(
            mid,
            provider="opencode_go",
            task_kind=task_kind,
            context_length=int(item.get("context_length") or 0),
            context_chars=context_chars,
            wants_json=wants_json,
        )
        # Bonus per i modelli Go ad alta capienza mensile
        low = mid.lower()
        if any(k in low for k in ("glm-5.3-flash", "kimi-k2.7", "deepseek-v4.1-flash")):
            sc += 12.0
        if sc > 0:
            ranked.append((sc, mid))
    ranked.sort(key=lambda x: x[0], reverse=True)
    picked = [m for _, m in ranked[:max_models]]
    if override:
        clean_ov = override.split("/", 1)[1] if override.startswith(("opencode-go/", "opencode/")) else override
        return [clean_ov] + [m for m in picked if m != clean_ov]
    return picked


def discover_opencode_cheap_paid_models(max_models: int = 4) -> list[str]:
    override = os.environ.get("OPENCODE_CHEAP_MODEL", "").strip()
    picked = list(OPENCODE_CHEAP_PAID_MODELS[:max_models])
    if override:
        clean_ov = override.split("/", 1)[1] if override.startswith(("opencode-cheap/", "opencode/")) else override
        return [clean_ov] + [m for m in picked if m != clean_ov]
    return picked


def _cfg_get(config: Any, key: str, default: Any = None) -> Any:
    if config is None:
        return default
    if isinstance(config, dict):
        return config.get(key, default)
    return getattr(config, key, default)


def detect_media_kind(model: str, config: Any, task_kind: str) -> str:
    t_low = str(task_kind or "").strip().lower()
    if t_low in IMAGE_TASK_KINDS:
        return "image_gen"
    if t_low in MUSIC_TASK_KINDS:
        return "song_audio"

    mods = [str(m).upper() for m in (_cfg_get(config, "response_modalities") or [])]
    if "AUDIO" in mods:
        return "song_audio"
    if "IMAGE" in mods:
        return "image_gen"

    m_low = str(model or "").lower()
    if any(k in m_low for k in ("lyria", "music", "audio")):
        return "song_audio"
    if any(k in m_low for k in ("imagen", "-image", "flux", "seedream")):
        return "image_gen"
    return ""


def _serialize_contents_to_openai_user_content(contents: Any) -> tuple[bool, Any]:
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
    if provider_name == "meta_muse":
        return 524_288
    if provider_name == "openrouter_free":
        key = "openrouter"
    elif provider_name == "opencode_go":
        key = "opencode_go"
    else:
        key = "opencode"
    cached = _MODEL_CATALOG_CACHE.get(key)
    if not cached:
        return 0
    for item in cached[1]:
        if isinstance(item, dict) and item.get("id") == model_id:
            return int(item.get("context_length") or 0)
    return 0


def _decode_media_from_data_uri(uri: str) -> tuple[bytes, str]:
    m = _DATA_URI_RE.search(str(uri or ""))
    if not m:
        return b"", ""
    mime = m.group(1).strip().lower()
    raw_b64 = re.sub(r"\s+", "", m.group(2))
    return base64.b64decode(raw_b64), mime


def _validate_image_quality(raw_bytes: bytes) -> tuple[bool, int, int, list[str]]:
    issues: list[str] = []
    if not raw_bytes:
        return False, 0, 0, ["tiny_image_payload"]
    if os.environ.get("TESTING") == "1" and len(raw_bytes) < 15_000:
        return True, 1024, 1024, []
    if len(raw_bytes) < 15_000:
        return False, 0, 0, ["tiny_image_payload"]

    is_known_hdr = (
        raw_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        or raw_bytes.startswith(b"\xff\xd8\xff")
        or (raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP")
    )
    if not is_known_hdr:
        return False, 0, 0, ["invalid_image_header"]

    width, height = 0, 0
    try:
        from PIL import Image, ImageStat

        img = Image.open(io.BytesIO(raw_bytes))
        width, height = img.size
        if width * height > 40_000_000:
            return False, width, height, ["oversized_image"]
        if width < 512 or height < 512:
            issues.append("low_resolution")
            return False, width, height, issues
        stat = ImageStat.Stat(img.convert("RGB"))
        if max(stat.stddev) < 5.0:
            issues.append("flat_blank_image")
            return False, width, height, issues
    except ImportError:
        pass
    except Exception:
        return False, 0, 0, ["corrupt_image"]

    return True, width, height, issues


def _validate_audio_quality(raw_bytes: bytes) -> tuple[bool, list[str]]:
    if not raw_bytes or len(raw_bytes) < 50_000:
        return False, ["tiny_audio_payload"]
    is_audio_hdr = (
        raw_bytes[:4] in (b"RIFF", b"OggS", b"fLaC")
        or raw_bytes[:3] == b"ID3"
        or raw_bytes[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")
        or b"ftyp" in raw_bytes[:16]
    )
    if not is_audio_hdr:
        return False, ["invalid_audio_header"]
    return True, []


def _extract_openrouter_media_payload(data: dict, media_kind: str) -> tuple[bytes, str]:
    if media_kind == "image_gen":
        for item in data.get("data") or []:
            if not isinstance(item, dict):
                continue
            if item.get("b64_json"):
                return base64.b64decode(str(item["b64_json"])), "image/png"
            url = str(item.get("url") or "")
            if url.startswith("data:"):
                raw, mime = _decode_media_from_data_uri(url)
                if raw:
                    return raw, mime or "image/png"
    choices = data.get("choices") or []
    if not choices:
        return b"", ""
    msg = choices[0].get("message") or {}

    if media_kind == "image_gen":
        for img_item in msg.get("images") or []:
            if isinstance(img_item, dict):
                url = (img_item.get("image_url") or {}).get("url") or img_item.get("url") or ""
                if isinstance(url, str) and url.startswith("data:"):
                    raw, mime = _decode_media_from_data_uri(url)
                    if raw:
                        return raw, mime or "image/png"
        content = msg.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict):
                    url = (part.get("image_url") or {}).get("url") or ""
                    if isinstance(url, str) and url.startswith("data:"):
                        raw, mime = _decode_media_from_data_uri(url)
                        if raw:
                            return raw, mime or "image/png"
        elif isinstance(content, str) and "data:image/" in content:
            return _decode_media_from_data_uri(content)
    else:
        audio_obj = msg.get("audio")
        if isinstance(audio_obj, dict) and audio_obj.get("data"):
            raw = base64.b64decode(str(audio_obj["data"]))
            fmt = str(audio_obj.get("format") or "wav").lower()
            return raw, f"audio/{fmt}"
        content = msg.get("content")
        if isinstance(content, str) and "data:audio/" in content:
            return _decode_media_from_data_uri(content)

    return b"", ""


def _call_openrouter_media(
    *,
    api_key: str,
    model_id: str,
    media_kind: str,
    user_content: Any,
    endpoint: str = "chat",
    timeout: int = 90,
) -> UnifiedAIResponse:
    prompt_str = user_content if isinstance(user_content, str) else json.dumps(user_content, ensure_ascii=False)
    if media_kind == "image_gen" and str(endpoint or "").lower() == "images":
        url = f"{OPENROUTER_BASE_URL}/images/generations"
        payload: dict[str, Any] = {
            "model": model_id,
            "prompt": prompt_str,
            "response_format": "b64_json",
        }
    else:
        url = f"{OPENROUTER_BASE_URL}/chat/completions"
        modalities = ["image", "text"] if media_kind == "image_gen" else ["audio", "text"]
        payload = {
            "model": model_id,
            "messages": [{"role": "user", "content": user_content}],
            "modalities": modalities,
        }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": _referer_url(),
        "X-Title": "MusicCreation",
    }
    t0 = time.monotonic()
    try:
        data = _http_post_json(url, headers=headers, payload=payload, timeout=timeout)
        raw_bytes, mime = _extract_openrouter_media_payload(data, media_kind)
        lat = time.monotonic() - t0
        if media_kind == "image_gen":
            valid, w, h, issues = _validate_image_quality(raw_bytes)
            q_score, q_issues = ai_quality_tracker.evaluate_media_quality(
                media_kind="image_gen", ok=valid, byte_size=len(raw_bytes), width=w, height=h, latency_s=lat, issues=issues
            )
        else:
            valid, issues = _validate_audio_quality(raw_bytes)
            q_score, q_issues = ai_quality_tracker.evaluate_media_quality(
                media_kind="song_audio", ok=valid, byte_size=len(raw_bytes), latency_s=lat, issues=issues
            )

        ai_quality_tracker.record_run(
            task_kind=media_kind,
            provider="openrouter_free",
            model_id=model_id,
            prompt_profile="openrouter_media",
            prompt_text=prompt_str,
            ok=valid,
            quality_score=q_score,
            latency_s=lat,
            issues=q_issues,
        )
        if not valid:
            raise ValueError(f"Qualità media insufficiente ({', '.join(q_issues)})")

        record_runtime_health("openrouter_free", model_id, ok=True, latency_s=lat)
        usage = data.get("usage") or {}
        label_model = model_id if model_id.startswith("openrouter/") else f"openrouter/{model_id}"
        return UnifiedAIResponse(
            "",
            provider="openrouter_free",
            model_used=label_model,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            total_tokens=int(usage.get("total_tokens") or 0),
            media_bytes=raw_bytes,
            media_mime_type=mime or ("image/png" if media_kind == "image_gen" else "audio/wav"),
        )
    except Exception as exc:
        lat = time.monotonic() - t0
        record_runtime_health("openrouter_free", model_id, ok=False, latency_s=lat)
        if "Qualità media insufficiente" not in str(exc):
            ai_quality_tracker.record_run(
                task_kind=media_kind,
                provider="openrouter_free",
                model_id=model_id,
                prompt_profile="openrouter_media",
                prompt_text=prompt_str,
                ok=False,
                quality_score=0.0,
                latency_s=lat,
                issues=["api_error"],
            )
        raise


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
    if provider_name == "meta_muse":
        payload["reasoning_effort"] = get_meta_muse_reasoning_effort(task_kind)
    max_tok = _cfg_get(config, "max_output_tokens")
    if provider_name == "opencode_cheap":
        payload["max_tokens"] = min(int(max_tok), 2048) if max_tok is not None else 2048
    elif max_tok is not None:
        payload["max_tokens"] = int(max_tok)
    if wants_json:
        payload["response_format"] = {"type": "json_object"}

    ua = os.environ.get("OPENCODE_USER_AGENT", "MusicCreation/1.0").strip() or "MusicCreation/1.0"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": ua,
    }
    if provider_name == "openrouter_free":
        headers["HTTP-Referer"] = _referer_url()
        headers["X-Title"] = "MusicCreation"
    elif provider_name == "opencode_go":
        headers["x-opencode-session"] = _get_opencode_session_id()

    prompt_for_hash = (
        adapted["user_content"]
        if isinstance(adapted["user_content"], str)
        else json.dumps(adapted["user_content"], ensure_ascii=False)
    )
    url = f"{base_url.rstrip('/')}/chat/completions"
    t0 = time.monotonic()
    schema_ok = True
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

        try:
            final_text, parsed = _validate_structured_output(raw_text, response_schema, response_mime)
        except Exception:
            schema_ok = False
            raise

        if min_text_chars > 0 and len(final_text.strip()) < min_text_chars:
            raise ValueError(f"{provider_name}/{model_id}: output troppo corto ({len(final_text.strip())} < {min_text_chars})")

        lat = time.monotonic() - t0
        record_runtime_health(provider_name, model_id, ok=True, latency_s=lat)
        q_score, q_issues = ai_quality_tracker.evaluate_text_quality(
            final_text,
            ok=True,
            schema_valid=schema_ok,
            wants_json=wants_json,
            min_text_chars=min_text_chars,
            latency_s=lat,
        )
        ai_quality_tracker.record_run(
            task_kind=task_kind,
            provider=provider_name,
            model_id=model_id,
            prompt_profile=adapted["profile"],
            prompt_text=prompt_for_hash,
            prompt_trimmed=bool(adapted["trimmed"]),
            ok=True,
            quality_score=q_score,
            latency_s=lat,
            issues=q_issues,
        )
    except Exception:
        lat = time.monotonic() - t0
        record_runtime_health(provider_name, model_id, ok=False, latency_s=lat)
        fail_issues = ["schema_invalid"] if not schema_ok else ["api_error"]
        ai_quality_tracker.record_run(
            task_kind=task_kind,
            provider=provider_name,
            model_id=model_id,
            prompt_profile=adapted["profile"],
            prompt_text=prompt_for_hash,
            prompt_trimmed=bool(adapted["trimmed"]),
            ok=False,
            quality_score=0.0,
            latency_s=lat,
            issues=fail_issues,
        )
        raise

    usage = data.get("usage") or {}
    if provider_name == "openrouter_free":
        label_model = model_id if model_id.startswith("openrouter/") else f"openrouter/{model_id}"
    elif provider_name == "opencode_go":
        base = model_id.split("/", 1)[1] if model_id.startswith(("opencode-go/", "opencode/")) else model_id
        label_model = f"opencode/{base}"
    elif provider_name == "opencode_cheap":
        base = model_id.split("/", 1)[1] if model_id.startswith(("opencode-cheap/", "opencode/")) else model_id
        label_model = f"opencode-cheap/{base}"
    else:
        label_model = model_id if "/" in model_id else f"opencode/{model_id}"

    return UnifiedAIResponse(
        final_text,
        parsed=parsed,
        provider=provider_name,
        model_used=label_model,
        prompt_tokens=int(usage.get("prompt_tokens") or 0),
        completion_tokens=int(usage.get("completion_tokens") or 0),
        total_tokens=int(usage.get("total_tokens") or 0),
    )


def _run_and_track_gemini_fallback(
    gemini_call_fn,
    *,
    task_kind: str,
    media_kind: str,
    contents: Any,
    wants_json: bool,
    min_text_chars: int,
    fallback_from: str = "",
) -> tuple[Any, str]:
    prompt_str = contents if isinstance(contents, str) else str(contents)[:1200]
    t0 = time.monotonic()
    try:
        resp, used = gemini_call_fn()
        lat = time.monotonic() - t0
        if media_kind:
            raw_bytes = b""
            cands = getattr(resp, "candidates", None) or []
            if cands:
                parts = getattr(getattr(cands[0], "content", None), "parts", None) or []
                for p in parts:
                    inl = getattr(p, "inline_data", None)
                    if inl and getattr(inl, "data", None):
                        raw_bytes = bytes(inl.data)
                        break
            q_score, q_issues = ai_quality_tracker.evaluate_media_quality(
                media_kind=media_kind,
                ok=bool(raw_bytes) or bool(getattr(resp, "text", "")),
                byte_size=len(raw_bytes),
                latency_s=lat,
            )
            prof = "gemini_media"
        else:
            q_score, q_issues = ai_quality_tracker.evaluate_text_quality(
                str(getattr(resp, "text", "") or ""),
                ok=True,
                schema_valid=True,
                wants_json=wants_json,
                min_text_chars=min_text_chars,
                latency_s=lat,
            )
            prof = "gemini_native"

        ai_quality_tracker.record_run(
            task_kind=media_kind or task_kind,
            provider="gemini",
            model_id=used,
            prompt_profile=prof,
            prompt_text=prompt_str,
            ok=True,
            quality_score=q_score,
            latency_s=lat,
            issues=q_issues,
            fallback_from=fallback_from,
        )
        return resp, used
    except Exception:
        lat = time.monotonic() - t0
        ai_quality_tracker.record_run(
            task_kind=media_kind or task_kind,
            provider="gemini",
            model_id="gemini",
            prompt_profile="gemini_media" if media_kind else "gemini_native",
            prompt_text=prompt_str,
            ok=False,
            quality_score=0.0,
            latency_s=lat,
            issues=["api_error"],
            fallback_from=fallback_from,
        )
        raise



def _call_meta_muse_chat(
    *,
    user_content: Any,
    config: Any = None,
    task_kind: str = "text",
    min_text_chars: int = 0,
    timeout: int = 60,
) -> UnifiedAIResponse:
    model_id = get_meta_muse_model()
    resp = _call_openai_compatible(
        provider_name="meta_muse",
        base_url=get_meta_muse_base_url(),
        api_key=get_meta_muse_api_key(),
        model_id=model_id,
        user_content=user_content,
        config=config,
        task_kind=task_kind,
        min_text_chars=min_text_chars,
        timeout=timeout,
    )
    resp.provider = "meta_muse"
    clean_mid = model_id.split("/", 1)[1] if model_id.startswith("meta/") else model_id
    resp.model_used = f"meta/{clean_mid}"
    return resp


def _call_meta_muse_image(
    *,
    user_content: Any,
    timeout: int = 90,
) -> UnifiedAIResponse:
    model_id = get_meta_muse_image_model()
    prompt_str = user_content if isinstance(user_content, str) else json.dumps(user_content, ensure_ascii=False)
    url = f"{get_meta_muse_base_url()}/images/generations"
    headers = {
        "Authorization": f"Bearer {get_meta_muse_api_key()}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model_id,
        "prompt": prompt_str,
        "n": 1,
        "response_format": "b64_json",
    }
    t0 = time.monotonic()
    try:
        data = _http_post_json(url, headers=headers, payload=payload, timeout=timeout)
        raw_bytes, mime = _extract_openrouter_media_payload(data, "image_gen")
        if not raw_bytes:
            for item in data.get("data") or []:
                img_url = str((item or {}).get("url") or "").strip() if isinstance(item, dict) else ""
                if img_url.startswith("https://"):
                    r_img = requests.get(img_url, timeout=30, stream=True)
                    r_img.raise_for_status()
                    raw_bytes = _read_capped(r_img, MAX_REMOTE_IMAGE_BYTES)
                    mime = (r_img.headers.get("Content-Type") or "image/png").split(";")[0].strip()
                    break
        lat = time.monotonic() - t0
        valid, w, h, issues = _validate_image_quality(raw_bytes)
        q_score, q_issues = ai_quality_tracker.evaluate_media_quality(
            media_kind="image_gen", ok=valid, byte_size=len(raw_bytes), width=w, height=h, latency_s=lat, issues=issues
        )
        ai_quality_tracker.record_run(
            task_kind="image_gen",
            provider="meta_muse",
            model_id=model_id,
            prompt_profile="meta_muse_image",
            prompt_text=prompt_str,
            ok=valid,
            quality_score=q_score,
            latency_s=lat,
            issues=q_issues,
        )
        if not valid:
            raise ValueError(f"Qualità immagine Meta Muse insufficiente ({', '.join(q_issues)})")
        record_runtime_health("meta_muse", model_id, ok=True, latency_s=lat)
        usage = data.get("usage") or {}
        clean_mid = model_id.split("/", 1)[1] if model_id.startswith("meta/") else model_id
        return UnifiedAIResponse(
            "",
            provider="meta_muse",
            model_used=f"meta/{clean_mid}",
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            total_tokens=int(usage.get("total_tokens") or 0),
            media_bytes=raw_bytes,
            media_mime_type=mime or "image/png",
        )
    except Exception as exc:
        lat = time.monotonic() - t0
        record_runtime_health("meta_muse", model_id, ok=False, latency_s=lat)
        if "Qualità immagine Meta Muse insufficiente" not in str(exc):
            ai_quality_tracker.record_run(
                task_kind="image_gen",
                provider="meta_muse",
                model_id=model_id,
                prompt_profile="meta_muse_image",
                prompt_text=prompt_str,
                ok=False,
                quality_score=0.0,
                latency_s=lat,
                issues=["api_error"],
            )
        raise


def _sniff_image_mime(raw_bytes: bytes) -> str:
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


def _extract_cloudflare_image_payload(data: dict) -> tuple[bytes, str]:
    """Estrae l'immagine dalla risposta Workers AI (result.image in base64) o OpenAI-compatibile."""
    raw_bytes, mime = _extract_openrouter_media_payload(data, "image_gen")
    if raw_bytes:
        return raw_bytes, mime or _sniff_image_mime(raw_bytes)

    candidates: list[str] = []
    result = data.get("result")
    if isinstance(result, dict):
        if result.get("image"):
            candidates.append(str(result["image"]))
        for item in result.get("data") or []:
            if isinstance(item, dict) and item.get("b64_json"):
                candidates.append(str(item["b64_json"]))
    if data.get("image"):
        candidates.append(str(data["image"]))
    for item in data.get("data") or []:
        if isinstance(item, dict) and item.get("b64_json"):
            candidates.append(str(item["b64_json"]))

    for candidate in candidates:
        candidate = candidate.strip()
        if not candidate:
            continue
        max_bytes = int(CLOUDFLARE_IMAGE_MAX_BYTES)
        max_b64_len = ((max_bytes + 2) // 3) * 4 + 4
        if candidate.startswith("data:"):
            if len(candidate) > max_b64_len + 128:
                raise ValueError(f"Immagine Cloudflare troppo grande (oltre {max_bytes} byte)")
            raw, cand_mime = _decode_media_from_data_uri(candidate)
            if raw:
                if len(raw) > max_bytes:
                    raise ValueError(f"Immagine Cloudflare troppo grande (oltre {max_bytes} byte)")
                return raw, cand_mime or _sniff_image_mime(raw)
            continue
        if len(candidate) > max_b64_len:
            raise ValueError(f"Immagine Cloudflare troppo grande (oltre {max_bytes} byte)")
        try:
            raw = base64.b64decode(candidate, validate=False)
        except Exception:
            continue
        if raw:
            if len(raw) > max_bytes:
                raise ValueError(f"Immagine Cloudflare troppo grande (oltre {max_bytes} byte)")
            return raw, _sniff_image_mime(raw)
    return b"", ""


def _cloudflare_run_url(model_id: str) -> str:
    base = get_cloudflare_ai_base_url()
    if base.endswith("/v1"):
        base = base[:-3]
    return f"{base}/run/{_validate_cloudflare_model_id(model_id)}"


def _call_cloudflare_image(
    *,
    user_content: Any,
    model_id: str = "",
    timeout: int = 90,
) -> UnifiedAIResponse:
    model = model_id or get_cloudflare_image_model()
    prompt_str = user_content if isinstance(user_content, str) else json.dumps(user_content, ensure_ascii=False)
    url = _cloudflare_run_url(model)
    headers = {
        "Authorization": f"Bearer {get_cloudflare_api_token()}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "prompt": prompt_str,
        "steps": _env_int("CLOUDFLARE_IMAGE_STEPS", 4, min_val=1),
    }
    t0 = time.monotonic()
    try:
        data = _http_post_json(url, headers=headers, payload=payload, timeout=timeout)
        raw_bytes, mime = _extract_cloudflare_image_payload(data)
        if not raw_bytes:
            error_items = data.get("errors") or []
            error_msgs = [
                str(item.get("message") if isinstance(item, dict) else item)
                for item in error_items
            ]
            detail = "; ".join(m for m in error_msgs if m)[:200] or "risposta senza immagine"
            raise ValueError(f"Cloudflare AI senza immagine: {detail}")
        lat = time.monotonic() - t0
        valid, w, h, issues = _validate_image_quality(raw_bytes)
        q_score, q_issues = ai_quality_tracker.evaluate_media_quality(
            media_kind="image_gen", ok=valid, byte_size=len(raw_bytes), width=w, height=h, latency_s=lat, issues=issues
        )
        ai_quality_tracker.record_run(
            task_kind="image_gen",
            provider="cloudflare_ai",
            model_id=model,
            prompt_profile="cloudflare_flux",
            prompt_text=prompt_str,
            ok=valid,
            quality_score=q_score,
            latency_s=lat,
            issues=q_issues,
        )
        if not valid:
            raise ValueError(f"Qualità immagine Cloudflare insufficiente ({', '.join(q_issues)})")
        record_runtime_health("cloudflare_ai", model, ok=True, latency_s=lat)
        _record_provider_circuit("cloudflare_image", ok=True)
        return UnifiedAIResponse(
            "",
            provider="cloudflare_ai",
            model_used=f"cloudflare/{model}",
            media_bytes=raw_bytes,
            media_mime_type=mime or "image/png",
        )
    except Exception as exc:
        lat = time.monotonic() - t0
        record_runtime_health("cloudflare_ai", model, ok=False, latency_s=lat)
        _record_provider_circuit("cloudflare_image", ok=False, error_msg=str(exc))
        if "Qualità immagine Cloudflare insufficiente" not in str(exc):
            ai_quality_tracker.record_run(
                task_kind="image_gen",
                provider="cloudflare_ai",
                model_id=model,
                prompt_profile="cloudflare_flux",
                prompt_text=prompt_str,
                ok=False,
                quality_score=0.0,
                latency_s=lat,
                issues=["api_error"],
            )
        raise


def generate_image(
    prompt: str,
    *,
    model_id: str = "",
    timeout: int = 0,
    fallback_fn=None,
) -> UnifiedAIResponse:
    """Genera un'immagine via Cloudflare FLUX, opzionalmente con fallback.

    Riusabile da altri script: con ``fallback_fn`` usa la cascata del router
    (Cloudflare -> Meta Muse/OpenRouter free -> Gemini) senza ritentare Cloudflare
    due volte; senza fallback chiama solo Cloudflare e rilancia l'eccezione.
    """
    if fallback_fn is not None:
        resp, _ = generate_with_free_cascade(
            fallback_fn,
            model="gemini-3.1-flash-lite-image",
            contents=prompt,
            task_kind="image_gen",
        )
        return resp
    return _call_cloudflare_image(
        user_content=prompt,
        model_id=model_id,
        timeout=timeout or _env_int("CLOUDFLARE_IMAGE_TIMEOUT_SEC", 90, min_val=15),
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
    media_kind = detect_media_kind(model, config, task_kind)
    wants_json = (_cfg_get(config, "response_schema") is not None) or (
        str(_cfg_get(config, "response_mime_type") or "").lower() == "application/json"
    )

    tools_cfg = _cfg_get(config, "tools")
    if tools_cfg:
        print("🔎 [Free AI Router] Tool nativi Gemini richiesti (es. Google Search), eseguo direttamente su Gemini.")
        return _run_and_track_gemini_fallback(
            gemini_call_fn,
            task_kind=task_kind,
            media_kind=media_kind,
            contents=contents,
            wants_json=wants_json,
            min_text_chars=min_text_chars,
        )

    supported, user_content = _serialize_contents_to_openai_user_content(contents)
    errors: list[str] = []

    if supported and media_kind == "image_gen" and is_cloudflare_image_enabled():
        cf_model = get_cloudflare_image_model()
        if not _is_provider_circuit_open("cloudflare_image"):
            try:
                resp = _call_cloudflare_image(
                    user_content=user_content,
                    timeout=_env_int("CLOUDFLARE_IMAGE_TIMEOUT_SEC", 90, min_val=15),
                )
                print(f"🎨 [Cloudflare AI] Immagine generata via {resp.model_used}")
                return resp, resp.model_used
            except Exception as exc:
                err_s = str(exc)
                errors.append(f"cloudflare/{cf_model}: {err_s[:110]}")
                print(f"🟡 [Cloudflare AI] {cf_model} non riuscito ({err_s[:110]}), passo al fallback...")
        else:
            errors.append("cloudflare_image: circuit_open")

    if is_meta_muse_enabled() and supported:
        if not media_kind:
            if not _is_provider_circuit_open("meta_muse"):
                meta_to = _env_int("META_MUSE_TIMEOUT_SEC", 60, min_val=10)
                try:
                    resp = _call_meta_muse_chat(
                        user_content=user_content,
                        config=config,
                        task_kind=task_kind,
                        min_text_chars=min_text_chars,
                        timeout=meta_to,
                    )
                    _record_provider_circuit("meta_muse", ok=True)
                    print(f"🔥 [Meta Muse AI] Completato via {resp.model_used} (effort={get_meta_muse_reasoning_effort(task_kind)})")
                    return resp, resp.model_used
                except Exception as exc:
                    err_s = str(exc)
                    _record_provider_circuit("meta_muse", ok=False, error_msg=err_s)
                    errors.append(f"meta/{get_meta_muse_model()}: {err_s[:110]}")
                    print(f"🟡 [Meta Muse AI] {get_meta_muse_model()} non riuscito ({err_s[:110]}), passo al fallback...")
            else:
                errors.append("meta_muse: circuit_open")
        elif media_kind == "image_gen" and is_meta_muse_image_enabled():
            if not _is_provider_circuit_open("meta_muse_image"):
                try:
                    resp = _call_meta_muse_image(
                        user_content=user_content,
                        timeout=_env_int("META_MUSE_IMAGE_TIMEOUT_SEC", 90, min_val=15),
                    )
                    _record_provider_circuit("meta_muse_image", ok=True)
                    print(f"🎨 [Meta Muse AI] Immagine generata via {resp.model_used}")
                    return resp, resp.model_used
                except Exception as exc:
                    err_s = str(exc)
                    _record_provider_circuit("meta_muse_image", ok=False, error_msg=err_s)
                    errors.append(f"meta/{get_meta_muse_image_model()}: {err_s[:110]}")
                    print(f"🟡 [Meta Muse AI] {get_meta_muse_image_model()} non riuscito ({err_s[:110]}), passo al fallback...")
            else:
                errors.append("meta_muse_image: circuit_open")

    if not prefer_free or not is_free_router_enabled():
        return _run_and_track_gemini_fallback(
            gemini_call_fn,
            task_kind=task_kind,
            media_kind=media_kind,
            contents=contents,
            wants_json=wants_json,
            min_text_chars=min_text_chars,
            fallback_from="; ".join(errors[:2]),
        )
    if not supported:
        return _run_and_track_gemini_fallback(
            gemini_call_fn,
            task_kind=task_kind,
            media_kind=media_kind,
            contents=contents,
            wants_json=wants_json,
            min_text_chars=min_text_chars,
        )

    if media_kind:
        or_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
        if or_key:
            media_entries = (
                discover_openrouter_free_image_models(max_models=2)
                if media_kind == "image_gen"
                else [{"id": m, "endpoint": "chat"} for m in discover_openrouter_free_media_models(media_kind, max_models=2)]
            )
            for entry in media_entries:
                or_m = str(entry.get("id") if isinstance(entry, dict) else entry or "").strip()
                ep = str(entry.get("endpoint") or "chat") if isinstance(entry, dict) else "chat"
                if not or_m:
                    continue
                try:
                    resp = _call_openrouter_media(
                        api_key=or_key,
                        model_id=or_m,
                        media_kind=media_kind,
                        user_content=user_content,
                        endpoint=ep,
                    )
                    print(f"🎨 [Free AI Router] {media_kind} generato via OpenRouter Free ({resp.model_used}, €0.00)")
                    return resp, resp.model_used
                except Exception as exc:
                    errors.append(f"openrouter/{or_m}: {str(exc)[:110]}")
        if errors:
            print(f"🟡 [Free AI Router] Media OpenRouter Free non idoneo ({'; '.join(errors[:2])}), passo a Gemini...")
        else:
            print(f"🟡 [Free AI Router] Nessun modello free di qualità su OpenRouter per {media_kind}, passo a Gemini...")
        return _run_and_track_gemini_fallback(
            gemini_call_fn,
            task_kind=task_kind,
            media_kind=media_kind,
            contents=contents,
            wants_json=False,
            min_text_chars=0,
            fallback_from="; ".join(errors[:2]),
        )

    ctx_chars = len(user_content) if isinstance(user_content, str) else len(json.dumps(user_content, ensure_ascii=False))
    cascade_start = time.monotonic()
    cascade_budget_s = _env_float("FREE_CASCADE_BUDGET_SEC", 55.0, min_val=0.0)
    max_attempts = _env_int("FREE_CASCADE_MAX_ATTEMPTS", 6, min_val=1)
    max_per_tier = _env_int("FREE_CASCADE_MAX_PER_TIER", 2, min_val=1)
    free_timeout_s = _env_int("FREE_AI_FREE_TIMEOUT_SEC", 20, min_val=5)
    paid_timeout_s = _env_int("FREE_AI_PAID_TIMEOUT_SEC", 30, min_val=5)
    attempts_used = 0
    budget_exhausted = False

    def _next_call_timeout(tier_timeout: int) -> int | None:
        nonlocal budget_exhausted
        if attempts_used >= max_attempts:
            budget_exhausted = True
            return None
        remaining = cascade_budget_s - (time.monotonic() - cascade_start)
        if remaining < 1.0:
            budget_exhausted = True
            return None
        return max(1, min(tier_timeout, int(remaining)))

    for provider in get_provider_priority(task_kind):
        if budget_exhausted:
            break
        if _is_provider_circuit_open(provider):
            errors.append(f"{provider}: circuit_open")
            continue

        if provider == "openrouter_free":
            or_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
            if not or_key:
                continue
            or_models = discover_openrouter_free_models(
                max_models=max_per_tier,
                task_kind=task_kind,
                context_chars=ctx_chars,
                wants_json=wants_json,
            )
            for or_model in or_models[:max_per_tier]:
                call_to = _next_call_timeout(free_timeout_s)
                if call_to is None:
                    break
                attempts_used += 1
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
                        timeout=call_to,
                    )
                    _record_provider_circuit("openrouter_free", ok=True)
                    print(f"🟢 [Free AI Router] Completato via OpenRouter Free ({resp.model_used}, €0.00)")
                    return resp, resp.model_used
                except Exception as exc:
                    err_s = str(exc)
                    _record_provider_circuit("openrouter_free", ok=False, error_msg=err_s)
                    errors.append(f"openrouter/{or_model}: {err_s[:110]}")
                    if _is_provider_circuit_open("openrouter_free") or any(
                        tok in err_s.lower() for tok in ("401", "403", "free-models-per-min", "free-models-per-day")
                    ):
                        break

        elif provider == "opencode_free":
            oc_key = os.environ.get("OPENCODE_API_KEY", "").strip()
            allow_public_oc = os.environ.get("OPENCODE_ZEN_ALLOW_PUBLIC", "1").strip().lower() not in ("0", "false", "no")
            if not (oc_key or allow_public_oc):
                continue
            effective_oc_key = oc_key or "public"
            oc_models = discover_opencode_free_models(
                max_models=max_per_tier,
                task_kind=task_kind,
                context_chars=ctx_chars,
                wants_json=wants_json,
            )
            for oc_model in oc_models[:max_per_tier]:
                call_to = _next_call_timeout(free_timeout_s)
                if call_to is None:
                    break
                attempts_used += 1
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
                        timeout=call_to,
                    )
                    _record_provider_circuit("opencode_free", ok=True)
                    print(f"🔵 [Free AI Router] Completato via OpenCode Zen Free ({resp.model_used}, €0.00)")
                    return resp, resp.model_used
                except Exception as exc:
                    err_s = str(exc)
                    _record_provider_circuit("opencode_free", ok=False, error_msg=err_s)
                    errors.append(f"opencode/{oc_model}: {err_s[:110]}")
                    if _is_provider_circuit_open("opencode_free") or any(tok in err_s for tok in ("401", "403")):
                        break

        elif provider == "opencode_cheap":
            oc_paid_key = os.environ.get("OPENCODE_API_KEY", "").strip()
            if not budget_exhausted and oc_paid_key and oc_paid_key != "test-key-no-ai-calls":
                use_go = os.environ.get("OPENCODE_USE_GO", "1").strip().lower() not in ("0", "false", "no", "off")
                if use_go and not _is_provider_circuit_open("opencode_go"):
                    for go_model in discover_opencode_go_models(
                        max_models=max_per_tier,
                        task_kind=task_kind,
                        context_chars=ctx_chars,
                        wants_json=wants_json,
                    )[:max_per_tier]:
                        call_to = _next_call_timeout(paid_timeout_s)
                        if call_to is None:
                            break
                        attempts_used += 1
                        try:
                            resp = _call_openai_compatible(
                                provider_name="opencode_go",
                                base_url=OPENCODE_GO_BASE_URL,
                                api_key=oc_paid_key,
                                model_id=go_model,
                                user_content=user_content,
                                config=config,
                                task_kind=task_kind,
                                min_text_chars=min_text_chars,
                                timeout=call_to,
                            )
                            _record_provider_circuit("opencode_go", ok=True)
                            print(f"🟣 [Free AI Router] Completato via OpenCode Go ({resp.model_used}, incluso nel piano)")
                            return resp, resp.model_used
                        except Exception as exc:
                            err_s = str(exc)
                            _record_provider_circuit("opencode_go", ok=False, error_msg=err_s)
                            errors.append(f"opencode-go/{go_model}: {err_s[:110]}")
                            if _is_provider_circuit_open("opencode_go") or any(tok in err_s for tok in ("401", "403", "MissingSessionID")):
                                break
                elif use_go:
                    errors.append("opencode_go: circuit_open")

                allow_cheap = os.environ.get("OPENCODE_ALLOW_CHEAP_PAID", "1").strip().lower() not in ("0", "false", "no", "off")
                if not budget_exhausted and allow_cheap and not _is_provider_circuit_open("opencode_cheap"):
                    for cheap_model in discover_opencode_cheap_paid_models(max_models=max_per_tier)[:max_per_tier]:
                        call_to = _next_call_timeout(paid_timeout_s)
                        if call_to is None:
                            break
                        attempts_used += 1
                        try:
                            resp = _call_openai_compatible(
                                provider_name="opencode_cheap",
                                base_url=OPENCODE_ZEN_BASE_URL,
                                api_key=oc_paid_key,
                                model_id=cheap_model,
                                user_content=user_content,
                                config=config,
                                task_kind=task_kind,
                                min_text_chars=min_text_chars,
                                timeout=call_to,
                            )
                            _record_provider_circuit("opencode_cheap", ok=True)
                            print(f"🔵 [Free AI Router] Completato via OpenCode Economico ({resp.model_used})")
                            return resp, resp.model_used
                        except Exception as exc:
                            err_s = str(exc)
                            _record_provider_circuit("opencode_cheap", ok=False, error_msg=err_s)
                            errors.append(f"opencode-cheap/{cheap_model}: {err_s[:110]}")
                            if _is_provider_circuit_open("opencode_cheap") or any(tok in err_s for tok in ("401", "403")):
                                break
                elif not budget_exhausted and allow_cheap:
                    errors.append("opencode_cheap: circuit_open")


    if errors:
        print(f"🟡 [Free AI Router] Modelli free non riusciti ({'; '.join(errors[:2])}), passo a Gemini...")
    return _run_and_track_gemini_fallback(
        gemini_call_fn,
        task_kind=task_kind,
        media_kind="",
        contents=contents,
        wants_json=wants_json,
        min_text_chars=min_text_chars,
        fallback_from="; ".join(errors[:2]),
    )
