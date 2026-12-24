import re

import requests
from requests.adapters import HTTPAdapter

_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=16, pool_maxsize=16)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)
_HTTP_SESSION.mount("http://", _HTTP_ADAPTER)


def _is_mock_fn(fn) -> bool:
    mod = str(getattr(fn, "__module__", "") or "")
    return mod.startswith("unittest.mock") or hasattr(fn, "assert_called")


DEFAULT_TIMEOUT = 15
_UNCONFIGURED = "api.github.com/repos//"


def redact(value) -> str:
    """Rimuove il token del bot Telegram da URL ed eccezioni."""
    return re.sub(r"(api[.]telegram[.]org/(?:file/)?bot)[0-9A-Za-z_:-]+", r"\1***", str(value))


def _guard(url, kwargs) -> None:
    kwargs.setdefault("timeout", DEFAULT_TIMEOUT)
    if _UNCONFIGURED in str(url):
        raise RuntimeError(
            "Repository non configurato: imposta BOT_REPO (owner/nome) e, per lo stato privato, STATE_REPO."
        )


def guarded_call(method, url, kwargs):
    """Richiesta con timeout obbligatorio, repository configurato ed errori senza token."""
    _guard(url, kwargs)
    try:
        return method(url, **kwargs)
    except requests.RequestException as exc:
        raise requests.RequestException(redact(exc)) from None


def _http_get(url, **kwargs):
    if _is_mock_fn(requests.get):
        return requests.get(url, **kwargs)
    return guarded_call(_HTTP_SESSION.get, url, kwargs)


def _http_post(url, **kwargs):
    if _is_mock_fn(requests.post):
        return requests.post(url, **kwargs)
    return guarded_call(_HTTP_SESSION.post, url, kwargs)


def _http_put(url, **kwargs):
    if _is_mock_fn(requests.put):
        return requests.put(url, **kwargs)
    return guarded_call(_HTTP_SESSION.put, url, kwargs)


def tg_post(method, payload, *, token="", http_post=None):
    poster = http_post or _http_post
    url = f"https://api.telegram.org/bot{token}/{method}"
    r = poster(url, json=payload, timeout=10)
    if getattr(r, "status_code", 200) == 400 and isinstance(payload, dict) and payload.get("parse_mode"):
        fb = dict(payload)
        fb.pop("parse_mode", None)
        r = poster(url, json=fb, timeout=10)
    return r
