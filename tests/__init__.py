"""
Protezione globale per la suite di test:
garantisce che NESSUN test possa consumare token AI o chiamare API LLM reali.
"""
import os

os.environ["TESTING"] = "1"
os.environ["OPENCODE_LLM_ROUTER"] = "0"
os.environ["AI_USAGE_TELEGRAM_NOTIFY"] = "0"

# Neutralizza eventuali chiavi AI reali presenti nell'ambiente (es. runner OpenCode o shell locale)
os.environ["GOOGLE_API_KEY"] = "test-key-no-ai-calls"
os.environ["GEMINI_API_KEY"] = ""
os.environ["OPENROUTER_API_KEY"] = ""
os.environ["OPENCODE_API_KEY"] = ""


def _block_real_ai_call(method_name: str):
    def _blocker(*args, **kwargs):
        raise RuntimeError(
            f"BLOCCATO: tentativo di chiamata reale a google.genai ({method_name}) durante i test unitari. "
            "Aggiungi un mock nel test invece di consumare token AI."
        )
    return _blocker


try:
    from google.genai import models as _genai_models

    for _cls_name in ("Models", "AsyncModels"):
        _cls = getattr(_genai_models, _cls_name, None)
        if _cls is None:
            continue
        for _method in ("generate_content", "generate_content_stream", "embed_content", "generate_images", "generate_videos"):
            if hasattr(_cls, _method):
                setattr(_cls, _method, _block_real_ai_call(f"{_cls_name}.{_method}"))
except Exception:
    pass
