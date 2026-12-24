"""Utility condivise: I/O JSON atomico, notifiche Telegram e helper comuni."""

import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path

from state_paths import get_state_dir, state_path  # noqa: F401  (re-export per compatibilità)

_log = logging.getLogger(__name__)

LANG_NAME_TO_CODE = {
    # Nomi estesi e codici a tre lettere -> codice ISO 639-1
    "italian": "it", "italiano": "it", "ita": "it",
    "english": "en", "inglese": "en", "eng": "en",
    "czech": "cs", "ceco": "cs", "cestina": "cs", "cze": "cs", "ces": "cs",
    "german": "de", "tedesco": "de", "deutsch": "de", "ger": "de", "deu": "de",
    "spanish": "es", "spagnolo": "es", "espanol": "es", "esp": "es", "spa": "es",
    "french": "fr", "francese": "fr", "francais": "fr", "fra": "fr",
    "romanian": "ro", "rumeno": "ro", "rom": "ro", "ron": "ro",
    "polish": "pl", "polacco": "pl", "pol": "pl",
    "albanian": "sq", "albanese": "sq", "alb": "sq", "sqi": "sq",
    "hungarian": "hu", "ungherese": "hu", "hun": "hu",
    "greek": "el", "greco": "el", "gre": "el", "ell": "el",
    "portuguese": "pt", "portoghese": "pt", "por": "pt",
}

SHORT_LANG_CODES = {
    "it": "it", "en": "en", "cs": "cs", "cz": "cs", "fr": "fr",
    "es": "es", "de": "de", "ro": "ro", "pl": "pl", "el": "el",
    "sq": "sq", "hu": "hu", "pt": "pt",
}

_LANG_INVALID_VALUES = {"none", "null", "n/a", "na", "auto", "und", "-"}
_BCP47_RE = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")

YT_QUOTA_COSTS = {
    "videos.list": 1,
    "videos.update": 50,
    "thumbnails.set": 50,
    "captions.insert": 400,
    "channels.update": 50,
    "playlists.insert": 50,
    "playlistItems.insert": 50,
    "commentThreads.insert": 50,
    "videos.delete": 50,
}


def load_json_safe(path: str | os.PathLike, default):
    """Legge un JSON in modo sicuro restituendo `default` se assente o corrotto.

    Se il file esiste ma non è JSON valido, lo mette da parte come ``*.corrupt-<ts>.bak``
    e logga un warning: così lo stato corrotto non sparisce in silenzio al salvataggio
    successivo e resta ispezionabile.
    """
    p = Path(path)
    if not p.is_file():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        backup = p.with_name(f"{p.name}.corrupt-{int(time.time())}.bak")
        try:
            p.replace(backup)
        except OSError:
            backup = None
        _log.warning(
            "JSON non valido in %s (%s): restituisco il default%s",
            p,
            exc,
            f", backup in {backup}" if backup else "",
        )
        return default


def load_json(path: str | os.PathLike, default):
    """Alias retrocompatibile di :func:`load_json_safe` per gli helper JSON condivisi."""
    return load_json_safe(path, default)


def save_json(path: str | os.PathLike, data) -> None:
    """Alias retrocompatibile di :func:`atomic_write_json` per gli helper JSON condivisi."""
    atomic_write_json(path, data)


def atomic_write_json(path: str | os.PathLike, data) -> None:
    """Scrive un JSON in modo atomico (temp file + fsync + os.replace) per evitare corruzioni parziali."""
    target = Path(path)
    parent = target.parent if str(target.parent) not in ("", ".") else Path(".")
    parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tf:
            tmp_path = tf.name
            json.dump(data, tf, indent=2, ensure_ascii=False)
            tf.flush()
            try:
                os.fsync(tf.fileno())
            except OSError:
                pass
        os.replace(tmp_path, str(target))
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def clip_text(text, limit: int) -> str:
    """Normalizza gli spazi e tronca `text` a `limit` caratteri con ellissi.

    Gestisce in modo sicuro limiti non positivi (ritorna stringa vuota) e limit=1
    (solo ellissi), evitando lo slicing fragile ``s[: limit - 1]``.
    """
    s = " ".join(str(text or "").split())
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        return s
    if limit <= 0:
        return ""
    if len(s) <= limit:
        return s
    if limit == 1:
        return "…"
    return s[: limit - 1] + "…"


def send_telegram_resilient(
    text,
    reply_markup: dict | None = None,
    *,
    token: str | None = None,
    chat_id: str | None = None,
    max_chars: int | None = 3900,
    timeout: int = 15,
    log_prefix: str = "Telegram",
) -> bool:
    """Invia un messaggio Telegram con fallback automatico senza ``parse_mode``.

    Legge ``TELEGRAM_TOKEN``/``TELEGRAM_CHAT_ID`` dall'ambiente quando non forniti.
    Restituisce ``True`` se il messaggio è stato inviato, ``False`` se le credenziali
    mancano o l'invio fallisce (senza propagare eccezioni ai chiamanti).
    """
    tok = (token if token is not None else os.environ.get("TELEGRAM_TOKEN", "")).strip()
    chat = (chat_id if chat_id is not None else os.environ.get("TELEGRAM_CHAT_ID", "")).strip()
    if not tok or not chat:
        return False

    payload: dict = {
        "chat_id": chat,
        "text": str(text or ""),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if max_chars is not None and int(max_chars) > 0:
        payload["text"] = payload["text"][: int(max_chars)]
    if reply_markup:
        payload["reply_markup"] = reply_markup

    import requests

    url = f"https://api.telegram.org/bot{tok}/sendMessage"
    try:
        resp = requests.post(url, json=payload, timeout=timeout)
        if getattr(resp, "ok", True):
            return True
        fallback = {k: v for k, v in payload.items() if k != "parse_mode"}
        retry = requests.post(url, json=fallback, timeout=timeout)
        return bool(getattr(retry, "ok", True))
    except Exception as exc:
        print(f"[{log_prefix}] Errore invio Telegram: {exc}")
        return False


def _canonicalize_bcp47(low: str) -> str:
    """Applica il casing canonico BCP-47: lingua minuscola, script Titlecase, regione MAIUSCOLA."""
    parts = low.split("-")
    out = [parts[0]]
    for sub in parts[1:]:
        if len(sub) == 4 and sub.isalpha():
            out.append(sub.capitalize())
        elif (len(sub) == 2 and sub.isalpha()) or (len(sub) == 3 and sub.isdigit()):
            out.append(sub.upper())
        else:
            out.append(sub)
    return "-".join(out)


def normalize_language_code(raw, default=None):
    """Normalizza nomi lingua e codici BCP-47 in un codice canonico (es. Italian->it, pt_br->pt-BR)."""
    s = str(raw or "").strip().replace("_", "-")
    if not s or s.lower() in _LANG_INVALID_VALUES:
        return default
    low = s.lower()
    if low in LANG_NAME_TO_CODE:
        return LANG_NAME_TO_CODE[low]
    if low in SHORT_LANG_CODES:
        return SHORT_LANG_CODES[low]
    if _BCP47_RE.match(low):
        return _canonicalize_bcp47(low)
    return default


def normalize_base_language(raw, default=None):
    """Restituisce il codice lingua base senza sottotag region/script (es. pt-BR->pt, Italian->it)."""
    code = normalize_language_code(raw)
    if code:
        return code.split("-")[0]
    return default


class YouTubeQuotaGuard:
    """Contatore locale della quota stimata YouTube Data API v3 per prevenire errori quotaExceeded."""

    def __init__(self, max_units: int | None = None):
        if max_units is None:
            try:
                max_units = int(os.environ.get("YT_DAILY_QUOTA_BUDGET", "8500"))
            except ValueError:
                max_units = 8500
        self.max_units = max(100, int(max_units))
        self.used_units = 0
        self.ops: list[tuple[str, int]] = []

    def estimate_proposal_cost(self, proposal: dict, mode: str) -> int:
        if not isinstance(proposal, dict):
            return 50
        if proposal.get("kind") == "channel_meta":
            return YT_QUOTA_COSTS["channels.update"] + 2

        cost = 0
        if mode == "delete":
            cost += YT_QUOTA_COSTS["videos.delete"]
        if mode in ("all", "meta"):
            cost += YT_QUOTA_COSTS["videos.list"] + YT_QUOTA_COSTS["videos.update"]
            missing_srt = ((proposal.get("drive_context") or {}).get("missing_srt")) or []
            if missing_srt:
                cost += YT_QUOTA_COSTS["captions.insert"] * len(missing_srt)
        if mode in ("all", "thumb") and proposal.get("preview_thumb_path"):
            cost += YT_QUOTA_COSTS["thumbnails.set"]
        return max(cost, 50)

    def remaining(self) -> int:
        return max(0, self.max_units - self.used_units)

    def can_afford(self, units: int) -> bool:
        return (self.used_units + max(0, int(units))) <= self.max_units

    def consume(self, units: int, label: str = "") -> int:
        u = max(0, int(units))
        self.used_units += u
        if label:
            self.ops.append((label, u))
        return self.used_units
