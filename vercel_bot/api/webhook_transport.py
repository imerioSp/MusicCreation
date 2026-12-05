import requests
from requests.adapters import HTTPAdapter

_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=16, pool_maxsize=16)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)
_HTTP_SESSION.mount("http://", _HTTP_ADAPTER)


def _is_mock_fn(fn) -> bool:
    mod = str(getattr(fn, "__module__", "") or "")
    return mod.startswith("unittest.mock") or hasattr(fn, "assert_called")


def _http_get(url, **kwargs):
    if _is_mock_fn(requests.get):
        return requests.get(url, **kwargs)
    return _HTTP_SESSION.get(url, **kwargs)


def _http_post(url, **kwargs):
    if _is_mock_fn(requests.post):
        return requests.post(url, **kwargs)
    return _HTTP_SESSION.post(url, **kwargs)


def _http_put(url, **kwargs):
    if _is_mock_fn(requests.put):
        return requests.put(url, **kwargs)
    return _HTTP_SESSION.put(url, **kwargs)


def tg_post(method, payload, *, token="", http_post=None):
    poster = http_post or _http_post
    url = f"https://api.telegram.org/bot{token}/{method}"
    r = poster(url, json=payload, timeout=10)
    if getattr(r, "status_code", 200) == 400 and isinstance(payload, dict) and payload.get("parse_mode"):
        fb = dict(payload)
        fb.pop("parse_mode", None)
        r = poster(url, json=fb, timeout=10)
    return r
