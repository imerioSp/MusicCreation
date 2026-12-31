"""Configurazione dei client e dei modelli AI usati dal progetto."""

import free_ai_router
import prompt_adapter
import os

try:
    from google.genai import types
except ImportError:
    types = None

try:
    from google import genai as _genai_mod
except ImportError:
    _genai_mod = None

_GENAI_CLIENTS: dict[tuple[str, str], object] = {}


def clear_genai_client_cache() -> None:
    _GENAI_CLIENTS.clear()


def get_genai_client(*, api_version: str | None = None, api_key: str | None = None):
    """Restituisce un genai.Client lazy e cachato per (api_key, api_version) senza side effect all'import."""
    key = str(api_key if api_key is not None else os.environ.get("GOOGLE_API_KEY", "")).strip()
    if not key or _genai_mod is None:
        return None
    ver = str(api_version or "").strip()
    client_cls = getattr(_genai_mod, "Client", None)
    if client_cls is None:
        return None
    is_mock_cls = (
        str(getattr(client_cls, "__module__", "")).startswith("unittest.mock")
        or hasattr(client_cls, "assert_called")
    )
    use_cache = (not is_mock_cls) and (os.environ.get("TESTING", "").strip() != "1")
    cache_key = (key, ver)
    if use_cache:
        cached = _GENAI_CLIENTS.get(cache_key)
        if cached is not None:
            return cached
    kwargs = {"api_key": key}
    if ver:
        kwargs["http_options"] = {"api_version": ver}
    cli = client_cls(**kwargs)
    if use_cache:
        _GENAI_CLIENTS[cache_key] = cli
    return cli


TEXT_MODEL = os.environ.get("GEMINI_TEXT_MODEL", "gemini-3.1-flash-lite").strip() or "gemini-3.1-flash-lite"
LITE_MODEL = os.environ.get("GEMINI_LITE_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"


def build_genai_config(
    *,
    system_instruction: str | None = None,
    response_schema=None,
    response_mime_type: str | None = None,
    temperature: float | None = None,
    thinking_budget: int | None = None,
    tools=None,
):
    """Costruisce GenerateContentConfig compatibile con tutte le versioni di google-genai."""
    if types is None:
        return None
    kwargs = {}
    if system_instruction:
        kwargs["system_instruction"] = system_instruction
    if response_mime_type:
        kwargs["response_mime_type"] = response_mime_type
    elif response_schema is not None:
        kwargs["response_mime_type"] = "application/json"
    if response_schema is not None:
        kwargs["response_schema"] = response_schema
    if temperature is not None:
        kwargs["temperature"] = float(temperature)
    if tools is not None:
        kwargs["tools"] = tools
    if thinking_budget is not None and hasattr(types, "ThinkingConfig"):
        try:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=int(thinking_budget))
        except Exception:
            pass
    try:
        return types.GenerateContentConfig(**kwargs)
    except TypeError:
        kwargs.pop("thinking_config", None)
        return types.GenerateContentConfig(**kwargs)


def _without_thinking(config):
    if config is None or types is None:
        return config
    if hasattr(config, "model_dump"):
        data = config.model_dump(exclude_none=True)
    elif isinstance(config, dict):
        data = dict(config)
    else:
        return config
    if "thinking_config" not in data:
        return config
    data.pop("thinking_config", None)
    try:
        return types.GenerateContentConfig(**data)
    except Exception:
        return config


def generate_with_fallback(
    client,
    model: str,
    contents,
    config=None,
    fallback_model: str | None = None,
    *,
    task_kind: str = "text",
    prefer_free: bool = True,
    min_text_chars: int = 0,
):
    """
    Router AI di default del repository:
      1) OpenRouter Free
      2) OpenCode Zen Free
      3) Gemini (con fallback 404 interno)
    """
    return free_ai_router.generate_with_free_cascade(
        lambda: _gemini_generate_with_fallback(client, model, contents, config=config, fallback_model=fallback_model, task_kind=task_kind),
        model=model,
        contents=contents,
        config=config,
        task_kind=task_kind,
        prefer_free=prefer_free,
        min_text_chars=min_text_chars,
    )


FALLBACK_TEXT_MODEL = globals().get("TEXT_MODEL") or "gemini-3.1-flash-lite"

def _adapt_gemini_inputs(model: str, contents, config, task_kind: str = "text"):
    """Adatta prompt/system_instruction per il modello Gemini effettivo (pass-through per media/audio e test mock)."""
    if not prompt_adapter.is_prompt_adaptation_enabled():
        return contents, config

    sys_instr = ""
    wants_json = False
    if isinstance(config, dict):
        sys_instr = str(config.get("system_instruction") or "")
        wants_json = bool(config.get("response_schema")) or str(config.get("response_mime_type") or "").lower() == "application/json"
    elif config is not None:
        sys_instr = str(getattr(config, "system_instruction", "") or "")
        wants_json = bool(getattr(config, "response_schema", None)) or str(getattr(config, "response_mime_type", "") or "").lower() == "application/json"

    adapted = prompt_adapter.adapt_api_prompt(
        model,
        system_instruction=sys_instr,
        user_content=contents,
        wants_json=wants_json,
        task_kind=task_kind,
        provider="gemini",
    )
    if adapted["profile"] == "gemini_media":
        return contents, config

    new_contents = adapted["user_content"]
    new_sys = adapted["system_instruction"]
    new_config = config

    if new_sys and new_sys != sys_instr:
        if isinstance(config, dict):
            new_config = {**config, "system_instruction": new_sys}
        elif config is not None and hasattr(config, "model_copy"):
            try:
                new_config = config.model_copy(update={"system_instruction": new_sys})
            except Exception:
                new_config = config
        elif config is None:
            try:
                from google.genai import types as _gtypes
                new_config = _gtypes.GenerateContentConfig(system_instruction=new_sys)
            except Exception:
                new_config = None

    return new_contents, new_config


def is_media_model(model: str, task_kind: str = "text") -> bool:
    """True per modelli audio/immagine/video che non devono mai ripiegare su TEXT_MODEL."""
    t_low = str(task_kind or "").strip().lower()
    m_low = str(model or "").strip().lower()
    if t_low in ("media_gemini", "image", "image_gen", "audio", "music", "song_audio"):
        return True
    return any(tok in m_low for tok in ("lyria", "imagen", "-image", "veo", "music"))


def resolve_used_model(resp, default_model: str) -> str:
    """Restituisce l'ID del modello effettivamente usato (es. openrouter/... vs Gemini)."""
    used = getattr(resp, "model_used", None)
    if isinstance(used, str) and used.strip():
        return used.strip()
    return str(default_model or TEXT_MODEL)


def create_gemini_client(api_key: str | None = None, *, api_version: str = "v1beta"):
    """Factory unificata per client Gemini SDK con api_version='v1beta' di default."""
    key = (api_key if api_key is not None else os.environ.get("GOOGLE_API_KEY", "")).strip()
    if not key:
        return None
    from google import genai
    return genai.Client(api_key=key, http_options={"api_version": api_version})


def _call_with_thinking_guard(client, model: str, contents, config):
    try:
        return client.models.generate_content(model=model, contents=contents, config=config)
    except Exception as exc:
        err_s = str(exc).lower()
        if "thinking" in err_s and ("400" in err_s or "invalid" in err_s or "not supported" in err_s):
            stripped = _without_thinking(config)
            if stripped is not config:
                print(f"[AI Config] thinking_config non supportato su {model}, riprovo senza thinking.")
                return client.models.generate_content(model=model, contents=contents, config=stripped)
        raise


def _gemini_generate_with_fallback(
    client,
    model: str,
    contents,
    config=None,
    fallback_model: str | None = None,
    *,
    task_kind: str = "text",
):
    """Chiamata diretta a Gemini SDK con adattamento prompt, guardia media e fallback 404 ri-adattato."""
    if client is None:
        raise RuntimeError("Client Gemini non configurato (GOOGLE_API_KEY mancante).")

    media_call = is_media_model(model, task_kind=task_kind)
    default_text_fb = globals().get("FALLBACK_TEXT_MODEL") or globals().get("TEXT_MODEL") or "gemini-3.1-flash-lite"
    if media_call:
        # Mai ripiegare un modello audio/immagine su un modello testuale
        fb = fallback_model if (fallback_model and fallback_model not in (TEXT_MODEL, default_text_fb)) else None
    else:
        fb = fallback_model or default_text_fb

    ad_contents, ad_config = _adapt_gemini_inputs(model, contents, config, task_kind=task_kind)
    try:
        resp = _call_with_thinking_guard(client, model, ad_contents, ad_config)
        return resp, model
    except Exception as exc:
        err_s = str(exc).lower()
        is_not_found = ("404" in err_s) or ("not_found" in err_s) or ("not found" in err_s)
        if is_not_found and fb and fb != model:
            print(f"[AI Config] Modello {model} non disponibile ({str(exc)[:120]}), fallback su {fb}.")
            fb_contents, fb_config = _adapt_gemini_inputs(fb, contents, config, task_kind=task_kind)
            resp = _call_with_thinking_guard(client, fb, fb_contents, fb_config)
            return resp, fb
        raise



def smart_generate_content(
    client,
    model: str,
    contents,
    config=None,
    *,
    fallback_model: str | None = None,
    task_kind: str = "text",
    prefer_free: bool = True,
    min_text_chars: int = 0,
):
    """
    Wrapper unificato drop-in per tutte le chiamate AI del repository:
    OpenRouter Free -> OpenCode Zen Free -> Gemini (o diretto su Gemini per audio/immagini canzoni).
    Ritorna l'oggetto risposta compatibile con `client.models.generate_content(...)`.
    """
    resp, _used = free_ai_router.generate_with_free_cascade(
        lambda: _gemini_generate_with_fallback(client, model, contents, config=config, fallback_model=fallback_model, task_kind=task_kind),
        model=model,
        contents=contents,
        config=config,
        task_kind=task_kind,
        prefer_free=prefer_free,
        min_text_chars=min_text_chars,
    )
    return resp

