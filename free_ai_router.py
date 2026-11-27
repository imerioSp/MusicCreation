import base64
import io
import json
import os
import re
import time
from types import SimpleNamespace
from typing import Any

import requests

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENCODE_ZEN_BASE_URL = "https://opencode.ai/zen/v1"

OPENROUTER_FALLBACK_MODELS = [
    "openrouter/free",
    "nvidia/nemotron-3-ultra:free",
    "baidu/ernie-5.5-flash-preview:free",
    "nvidia/nemotron-3.5-lightning:free",
    "google/gemma-4-26b-a4b-it:free",
]

OPENCODE_ZEN_FALLBACK_MODELS = [
    "deepseek-v4.1-flash-free",
    "glm-5.3-flash-free",
    "nemotron-3-ultra-free",
    "x-preview-f-free",
    "nemotron-3.5-lightning-free",
    "big-pickle",
]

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

_PREFERRED_MODEL_TOKENS = (
    ("nemotron-3-ultra", 26),
    ("deepseek-v4", 25),
    ("ernie-5.5", 24),
    ("glm-5", 23),
    ("qwen3-coder", 22),
    ("qwen3", 20),
    ("deepseek-r1", 20),
    ("gemma-4-31b", 20),
    ("gemma-4-26b", 19),
    ("nemotron-3.5-super", 19),
    ("nemotron-3.5-lightning", 18),
    ("x-preview-f", 17),
    ("deepseek", 16),
    ("big-pickle", 14),
    ("llama-3.3-70b", 14),
    ("flash", 6),
)

_MODEL_CACHE: dict[str, tuple[float, list[str]]] = {}
_CACHE_TTL_SEC = 900.0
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


def _score_free_model(model_id: str, context_length: int = 0) -> float:
    low = str(model_id or "").lower()
    if any(tok in low for tok in _EXCLUDE_MODEL_TOKENS):
        return -100.0
    score = 50.0
    for tok, bonus in _PREFERRED_MODEL_TOKENS:
        if tok in low:
            score += bonus
    if context_length >= 500_000:
        score += 12.0
    elif context_length >= 200_000:
        score += 7.0
    elif 0 < context_length < 32_000:
        score -= 10.0
    return score


def discover_openrouter_free_models(max_models: int = 3) -> list[str]:
    """Scopre dinamicamente i migliori modelli gratuiti su OpenRouter + router ufficiale openrouter/free."""
    override = os.environ.get("OPENROUTER_FREE_MODEL", "").strip()
    now = time.monotonic()
    cached = _MODEL_CACHE.get("openrouter")
    if cached and (now - cached[0]) < _CACHE_TTL_SEC:
        base_list = list(cached[1])
    else:
        ranked: list[tuple[float, str]] = []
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
                sc = _score_free_model(mid, int(item.get("context_length") or 0))
                if sc > 0:
                    ranked.append((sc, mid))
        except Exception:
            ranked = []

        ranked.sort(key=lambda x: x[0], reverse=True)
        picked = [m for _, m in ranked[:max_models]]
        if "openrouter/free" not in picked:
            picked.append("openrouter/free")
        base_list = picked if ranked else list(OPENROUTER_FALLBACK_MODELS)
        _MODEL_CACHE["openrouter"] = (now, base_list)

    if override:
        return [override] + [m for m in base_list if m != override]
    return base_list


def discover_opencode_free_models(max_models: int = 3) -> list[str]:
    """Scopre dinamicamente i modelli gratuiti su OpenCode Zen (/zen/v1/models)."""
    override = os.environ.get("OPENCODE_FREE_MODEL", "").strip()
    now = time.monotonic()
    cached = _MODEL_CACHE.get("opencode")
    if cached and (now - cached[0]) < _CACHE_TTL_SEC:
        base_list = list(cached[1])
    else:
        ranked: list[tuple[float, str]] = []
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
                sc = _score_free_model(mid)
                if sc > 0:
                    ranked.append((sc, mid))
        except Exception:
            ranked = []

        ranked.sort(key=lambda x: x[0], reverse=True)
        base_list = [m for _, m in ranked[:max_models]] if ranked else list(OPENCODE_ZEN_FALLBACK_MODELS[:max_models])
        _MODEL_CACHE["opencode"] = (now, base_list)

    if override:
        clean_ov = override.split("/", 1)[1] if override.startswith("opencode/") else override
        return [clean_ov] + [m for m in base_list if m != clean_ov]
    return base_list


def _cfg_get(config: Any, key: str, default: Any = None) -> Any:
    if config is None:
        return default
    if isinstance(config, dict):
        return config.get(key, default)
    return getattr(config, key, default)


def _config_requires_gemini_media(model: str, config: Any, task_kind: str) -> bool:
    """Identifica generazione audio/canzoni (Lyria) o generazione immagini che richiedono Gemini diretto."""
    if str(task_kind or "").lower() in ("audio", "music", "song_audio", "image", "image_gen", "media_gemini"):
        return True
    m_low = str(model or "").lower()
    if any(k in m_low for k in ("lyria", "imagen", "-image", "veo", "music")):
        return True
    mods = _cfg_get(config, "response_modalities") or []
    for mod in mods:
        if str(mod).upper() in ("IMAGE", "AUDIO", "VIDEO"):
            return True
    return False


def _serialize_contents_to_openai_user_content(contents: Any) -> tuple[bool, Any]:
    """
    Converte `contents` stile google.genai (str o list di str / PIL.Image / Part)
    nel formato OpenAI Chat Completions. Ritorna (supported, user_content).
    """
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
        # PIL Image support (duck-typed per non richiedere PIL obbligatoriamente)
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
        # google.genai types.Part con inline_data
        inline = getattr(item, "inline_data", None)
        if inline is not None:
            mime = str(getattr(inline, "mime_type", "") or "").lower()
            raw_bytes = getattr(inline, "data", None)
            if mime.startswith("image/") and isinstance(raw_bytes, (bytes, bytearray)):
                b64 = base64.b64encode(raw_bytes).decode("ascii")
                parts_out.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
                has_media = True
                continue
            # Audio/PDF/Video binari: passa direttamente al fallback Gemini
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
    txt = _THINK_TAG_RE.sub("", str(raw_text or "")).strip()
    return txt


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
        json.loads(json_str)  # verifica che sia JSON valido
        return json_str, None
    return cleaned, None


def _call_openai_compatible(
    *,
    provider_name: str,
    base_url: str,
    api_key: str,
    model_id: str,
    user_content: Any,
    config: Any = None,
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

    messages = []
    if sys_parts:
        messages.append({"role": "system", "content": "\n\n".join(sys_parts)})
    messages.append({"role": "user", "content": user_content})

    payload: dict[str, Any] = {
        "model": model_id,
        "messages": messages,
    }
    temp = _cfg_get(config, "temperature")
    if temp is not None:
        payload["temperature"] = float(temp)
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
    try:
        data = _http_post_json(url, headers=headers, payload=payload, timeout=timeout)
    except Exception as exc:
        # Alcuni modelli free rifiutano response_format=json_object: ritenta senza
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
    Esegue la cascata multi-provider:
      1) OpenRouter Free (modello gratuito di qualità simile + openrouter/free)
      2) OpenCode Zen Free (modelli -free di OpenCode)
      3) Gemini (ultimo fallback — oppure diretto per audio/sound canzoni e immagini)
    """
    force_song_gemini = (
        task_kind in ("song_lyrics", "song_creation")
        and os.environ.get("SONG_WRITING_FORCE_GEMINI", "0").strip().lower() in ("1", "true", "yes")
    )
    if (
        not prefer_free
        or force_song_gemini
        or not is_free_router_enabled()
        or _config_requires_gemini_media(model, config, task_kind)
    ):
        resp, used = gemini_call_fn()
        return resp, used

    supported, user_content = _serialize_contents_to_openai_user_content(contents)
    if not supported:
        return gemini_call_fn()

    errors: list[str] = []

    # --- TIER 1: OpenRouter Free ---
    or_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if or_key:
        for or_model in discover_openrouter_free_models(max_models=3):
            try:
                resp = _call_openai_compatible(
                    provider_name="openrouter_free",
                    base_url=OPENROUTER_BASE_URL,
                    api_key=or_key,
                    model_id=or_model,
                    user_content=user_content,
                    config=config,
                    min_text_chars=min_text_chars,
                )
                print(f"🟢 [Free AI Router] Completato via OpenRouter Free ({resp.model_used}, €0.00)")
                return resp, resp.model_used
            except Exception as exc:
                errors.append(f"openrouter/{or_model}: {str(exc)[:110]}")

    # --- TIER 2: OpenCode Zen Free ---
    oc_key = os.environ.get("OPENCODE_API_KEY", "").strip()
    allow_public_oc = os.environ.get("OPENCODE_ZEN_ALLOW_PUBLIC", "1").strip().lower() not in ("0", "false", "no")
    if oc_key or allow_public_oc:
        effective_oc_key = oc_key or "public"
        for oc_model in discover_opencode_free_models(max_models=3):
            try:
                resp = _call_openai_compatible(
                    provider_name="opencode_free",
                    base_url=OPENCODE_ZEN_BASE_URL,
                    api_key=effective_oc_key,
                    model_id=oc_model,
                    user_content=user_content,
                    config=config,
                    min_text_chars=min_text_chars,
                )
                print(f"🔵 [Free AI Router] Fallback completato via OpenCode Zen Free ({resp.model_used}, €0.00)")
                return resp, resp.model_used
            except Exception as exc:
                errors.append(f"opencode/{oc_model}: {str(exc)[:110]}")

    # --- TIER 3: Gemini (ultimo fallback garantito) ---
    if errors:
        print(f"🟡 [Free AI Router] Modelli free non riusciti ({'; '.join(errors[:2])}), passo a Gemini...")
    return gemini_call_fn()
