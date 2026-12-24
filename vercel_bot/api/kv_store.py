"""Client REST leggero per Upstash Redis / Vercel KV (0 dipendenze extra, usa requests)."""
from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter

_KV_SESSION = requests.Session()
_KV_SESSION.mount("https://", HTTPAdapter(pool_connections=8, pool_maxsize=8))


def _kv_credentials() -> tuple[str, str]:
    url = (
        os.environ.get("UPSTASH_REDIS_REST_URL")
        or os.environ.get("KV_REST_API_URL")
        or ""
    ).strip().rstrip("/")
    token = (
        os.environ.get("UPSTASH_REDIS_REST_TOKEN")
        or os.environ.get("KV_REST_API_TOKEN")
        or ""
    ).strip()
    return url, token


def is_kv_configured() -> bool:
    url, token = _kv_credentials()
    return bool(url and token)


def _kv_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


def kv_get_json(key: str, default: Any = None, *, timeout: float = 2.5) -> Any:
    url, token = _kv_credentials()
    if not url or not token:
        return default
    try:
        r = _KV_SESSION.get(
            f"{url}/get/{quote(str(key), safe='')}",
            headers=_kv_headers(token),
            timeout=timeout,
        )
        r.raise_for_status()
        raw = (r.json() or {}).get("result")
        if raw is None:
            return default
        if isinstance(raw, (dict, list)):
            return raw
        return json.loads(str(raw))
    except Exception as exc:
        print(f"[warn][kv_store] kv_get_json({key}) fallito: {type(exc).__name__}: {str(exc)[:120]}")
        return default


def kv_set_json(key: str, value: Any, *, timeout: float = 2.5, ex: int | None = None) -> bool:
    url, token = _kv_credentials()
    if not url or not token:
        return False
    try:
        serialized = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        cmd = ["SET", str(key), serialized]
        if ex:
            cmd += ["EX", max(1, int(ex))]
        r = _KV_SESSION.post(
            url,
            headers=_kv_headers(token),
            json=cmd,
            timeout=timeout,
        )
        r.raise_for_status()
        return True
    except Exception as exc:
        print(f"[warn][kv_store] kv_set_json({key}) fallito: {type(exc).__name__}: {str(exc)[:120]}")
        return False


def kv_set_nx_json(key: str, value: Any, ttl_seconds: int, *, timeout: float = 2.5) -> bool | None:
    """SET NX EX atomico. True=chiave acquisita, False=già presente, None=KV non configurato/errore."""
    url, token = _kv_credentials()
    if not url or not token:
        return None
    try:
        serialized = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        cmd = ["SET", str(key), serialized, "NX", "EX", max(1, int(ttl_seconds))]
        r = _KV_SESSION.post(url, headers=_kv_headers(token), json=cmd, timeout=timeout)
        r.raise_for_status()
        return str((r.json() or {}).get("result") or "").upper() == "OK"
    except Exception as exc:
        print(f"[warn][kv_store] kv_set_nx_json({key}) fallito: {type(exc).__name__}: {str(exc)[:120]}")
        return None


def kv_delete(key: str, *, timeout: float = 2.5) -> bool:
    url, token = _kv_credentials()
    if not url or not token:
        return False
    try:
        r = _KV_SESSION.post(url, headers=_kv_headers(token), json=["DEL", str(key)], timeout=timeout)
        r.raise_for_status()
        return True
    except Exception as exc:
        print(f"[warn][kv_store] kv_delete({key}) fallito: {type(exc).__name__}: {str(exc)[:120]}")
        return False


def kv_incr(key: str, amount: int = 1, *, timeout: float = 2.0) -> int | None:
    url, token = _kv_credentials()
    if not url or not token:
        return None
    try:
        cmd = ["INCRBY", str(key), int(amount)] if int(amount) != 1 else ["INCR", str(key)]
        r = _KV_SESSION.post(url, headers=_kv_headers(token), json=cmd, timeout=timeout)
        r.raise_for_status()
        res = (r.json() or {}).get("result")
        return int(res) if res is not None else None
    except Exception as exc:
        print(f"[warn][kv_store] kv_incr({key}) fallito: {type(exc).__name__}: {str(exc)[:120]}")
        return None
