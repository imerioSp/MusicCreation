import free_ai_router
import os

try:
    from google.genai import types
except ImportError:
    types = None

TEXT_MODEL = os.environ.get("GEMINI_TEXT_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash"
LITE_MODEL = os.environ.get("GEMINI_LITE_MODEL", "gemini-2.5-flash-lite").strip() or "gemini-2.5-flash-lite"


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
        lambda: _gemini_generate_with_fallback(client, model, contents, config=config, fallback_model=fallback_model),
        model=model,
        contents=contents,
        config=config,
        task_kind=task_kind,
        prefer_free=prefer_free,
        min_text_chars=min_text_chars,
    )


FALLBACK_TEXT_MODEL = globals().get("TEXT_MODEL") or "gemini-2.5-flash"

def _gemini_generate_with_fallback(client, model: str, contents, config=None, fallback_model: str | None = None):
    """Chiamata diretta a Gemini SDK con fallback modello 404/NOT_FOUND."""
    fb = fallback_model or globals().get("FALLBACK_TEXT_MODEL") or globals().get("TEXT_MODEL") or "gemini-2.5-flash"
    try:
        resp = client.models.generate_content(model=model, contents=contents, config=config)
        return resp, model
    except Exception as exc:
        err_s = str(exc).lower()
        is_not_found = ("404" in err_s) or ("not_found" in err_s) or ("not found" in err_s)
        if is_not_found and fb and fb != model:
            print(f"[AI Config] Modello {model} non disponibile ({str(exc)[:120]}), fallback su {fb}.")
            resp = client.models.generate_content(model=fb, contents=contents, config=config)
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
        lambda: _gemini_generate_with_fallback(client, model, contents, config=config, fallback_model=fallback_model),
        model=model,
        contents=contents,
        config=config,
        task_kind=task_kind,
        prefer_free=prefer_free,
        min_text_chars=min_text_chars,
    )
    return resp

