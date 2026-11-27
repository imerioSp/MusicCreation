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
    fallback_model: str = TEXT_MODEL,
):
    """Esegue generate_content con fallback automatico se il modello lite o thinking_config non sono supportati."""
    candidates = [model]
    if fallback_model and fallback_model != model:
        candidates.append(fallback_model)

    last_err = None
    for idx, cur_model in enumerate(candidates):
        try:
            resp = client.models.generate_content(
                model=cur_model,
                contents=contents,
                config=config,
            )
            return resp, cur_model
        except Exception as err:
            last_err = err
            low = str(err).lower()
            if "thinking" in low and config is not None:
                try:
                    resp = client.models.generate_content(
                        model=cur_model,
                        contents=contents,
                        config=_without_thinking(config),
                    )
                    return resp, cur_model
                except Exception as err2:
                    last_err = err2
                    low = str(err2).lower()
            is_model_err = any(
                tok in low for tok in ("404", "not found", "not_found", "unsupported", "invalid model", "permission")
            )
            if idx < len(candidates) - 1 and is_model_err:
                print(f"[AI Config] Modello {cur_model} non disponibile ({str(last_err)[:100]}), fallback su {candidates[idx + 1]}.")
                continue
            raise
    raise last_err
