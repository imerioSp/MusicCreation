"""
Guardia globale anti-consumo token AI per i test unitari.
Idempotente: può essere importata da tests/__init__.py e da tests/test_00_no_real_ai_calls.py.
"""
import os

try:
    from ._test_env import install_test_env
except ImportError:
    from tests.support._test_env import install_test_env

_INSTALLED = False


def _block_real_ai_call(target_name: str):
    def _blocker(*args, **kwargs):
        raise RuntimeError(
            f"BLOCCATO: tentativo di chiamata reale a google.genai ({target_name}) durante i test unitari. "
            "Aggiungi un mock nel test invece di consumare token AI."
        )
    return _blocker


def install_ai_guard() -> None:
    global _INSTALLED
    install_test_env()
    os.environ["TESTING"] = "1"
    os.environ["OPENCODE_LLM_ROUTER"] = "0"
    os.environ["FREE_AI_ROUTER_ENABLED"] = "0"
    os.environ["AI_USAGE_TELEGRAM_NOTIFY"] = "0"
    os.environ["GOOGLE_API_KEY"] = "test-key-no-ai-calls"
    os.environ["GEMINI_API_KEY"] = ""
    os.environ["OPENROUTER_API_KEY"] = ""
    os.environ["OPENCODE_API_KEY"] = ""
    os.environ["META_MUSE_ENABLED"] = "0"
    os.environ["META_MUSE_IMAGE_ENABLED"] = "0"
    os.environ["META_MUSE_API_KEY"] = ""
    os.environ["META_API_KEY"] = ""
    os.environ["MODEL_API_KEY"] = ""

    if _INSTALLED:
        return

    try:
        from google.genai import models as _genai_models

        for cls_name in ("Models", "AsyncModels"):
            cls = getattr(_genai_models, cls_name, None)
            if cls is None:
                continue
            for method in ("generate_content", "generate_content_stream", "embed_content", "generate_images", "generate_videos"):
                if hasattr(cls, method):
                    setattr(cls, method, _block_real_ai_call(f"{cls_name}.{method}"))
    except Exception:
        pass

    try:
        from google.genai import _api_client as _genai_api

        base_cls = getattr(_genai_api, "BaseApiClient", None)
        if base_cls is not None:
            for method in ("request", "request_streamed", "async_request", "async_request_streamed"):
                if hasattr(base_cls, method):
                    setattr(base_cls, method, _block_real_ai_call(f"BaseApiClient.{method}"))
    except Exception:
        pass

    _INSTALLED = True
