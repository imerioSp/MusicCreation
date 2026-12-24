"""
Guardie globali per i test unitari:

- nessuna chiamata reale ai modelli AI (google.genai);
- nessuna connessione di rete reale (socket, HTTP) quando ``TESTING=1``.

Sono idempotenti: possono essere importate da ``tests/__init__.py`` e da
``tests/test_00_no_real_ai_calls.py``.
"""
import ipaddress
import os
import socket

try:
    from ._test_env import install_test_env
except ImportError:
    from tests.support._test_env import install_test_env

_INSTALLED = False
_NETWORK_INSTALLED = False
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0", ""}


def _block_real_ai_call(target_name: str):
    def _blocker(*args, **kwargs):
        raise RuntimeError(
            f"BLOCCATO: tentativo di chiamata reale a google.genai ({target_name}) durante i test unitari. "
            "Aggiungi un mock nel test invece di consumare token AI."
        )
    return _blocker


def _is_local_address(address) -> bool:
    """True per indirizzi locali o family senza host (es. AF_UNIX).

    I test possono ancora avviare server locali su localhost; la guardia ferma
    solo le connessioni verso host esterni.
    """
    if not isinstance(address, tuple) or not address:
        return True
    host = address[0]
    if not isinstance(host, str):
        return True
    if host in _LOCAL_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _block_real_network_call(target_name: str, address):
    host = address[0] if isinstance(address, tuple) and address else address
    raise RuntimeError(
        f"BLOCCATO: connessione di rete reale verso {host!r} ({target_name}) durante i test con TESTING=1. "
        "Usa un mock (es. patch di requests/socket) invece di contattare il servizio."
    )


def install_network_guard() -> None:
    """Blocca socket e risoluzione DNS verso host non locali.

    Copre anche le librerie HTTP (requests, urllib, http.client) perché alla fine
    usano ``socket``. Le connessioni verso localhost restano permesse per i test
    che avviano un server locale.
    """
    global _NETWORK_INSTALLED
    if _NETWORK_INSTALLED:
        return

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_create_connection = socket.create_connection
    real_getaddrinfo = socket.getaddrinfo

    def guarded_connect(self, address):
        if not _is_local_address(address):
            _block_real_network_call("socket.connect", address)
        return real_connect(self, address)

    def guarded_connect_ex(self, address):
        if not _is_local_address(address):
            _block_real_network_call("socket.connect_ex", address)
        return real_connect_ex(self, address)

    def guarded_create_connection(address, *args, **kwargs):
        if not _is_local_address(address):
            _block_real_network_call("socket.create_connection", address)
        return real_create_connection(address, *args, **kwargs)

    def guarded_getaddrinfo(host, *args, **kwargs):
        if host not in _LOCAL_HOSTS and not _is_local_address((host,)):
            _block_real_network_call("socket.getaddrinfo", (host,))
        return real_getaddrinfo(host, *args, **kwargs)

    socket.socket.connect = guarded_connect
    socket.socket.connect_ex = guarded_connect_ex
    socket.create_connection = guarded_create_connection
    socket.getaddrinfo = guarded_getaddrinfo
    _NETWORK_INSTALLED = True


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

    install_network_guard()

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
