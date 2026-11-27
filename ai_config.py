import free_ai_router
import prompt_adapter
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
        lambda: _gemini_generate_with_fallback(client, model, contents, config=config, fallback_model=fallback_model, task_kind=task_kind),
        model=model,
        contents=contents,
        config=config,
        task_kind=task_kind,
        prefer_free=prefer_free,
        min_text_chars=min_text_chars,
    )


FALLBACK_TEXT_MODEL = globals().get("TEXT_MODEL") or "gemini-2.5-flash"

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


def _gemini_generate_with_fallback(
    client,
    model: str,
    contents,
    config=None,
    fallback_model: str | None = None,
    *,
    task_kind: str = "text",
):
    """Chiamata diretta a Gemini SDK con adattamento prompt per modello + fallback 404/NOT_FOUND ri-adattato."""
    fb = fallback_model or globals().get("FALLBACK_TEXT_MODEL") or globals().get("TEXT_MODEL") or "gemini-2.5-flash"
    ad_contents, ad_config = _adapt_gemini_inputs(model, contents, config, task_kind=task_kind)
    try:
        resp = client.models.generate_content(model=model, contents=ad_contents, config=ad_config)
        return resp, model
    except Exception as exc:
        err_s = str(exc).lower()
        is_not_found = ("404" in err_s) or ("not_found" in err_s) or ("not found" in err_s)
        if is_not_found and fb and fb != model:
            print(f"[AI Config] Modello {model} non disponibile ({str(exc)[:120]}), fallback su {fb}.")
            fb_contents, fb_config = _adapt_gemini_inputs(fb, contents, config, task_kind=task_kind)
            resp = client.models.generate_content(model=fb, contents=fb_contents, config=fb_config)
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

