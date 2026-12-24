"""Profili dei canali configurabili (nessun brand, handle o URL nel codice).

Il progetto lavora con due "slot" logici: ``channel_a`` (principale) e
``channel_b`` (secondario, orientato phonk/funk). Nomi pubblici, alias storici
e suffisso delle variabili d'ambiente arrivano da ``CHANNELS_CONFIG``: un JSON
inline oppure il percorso di un file JSON (vedi ``channels.example.json``)::

    {"channel_a": {"name": "My Channel", "aliases": ["old name"],
                   "env_suffix": "MYCHANNEL"},
     "channel_b": {"name": "My Phonk Channel"}}

Senza configurazione valgono nomi neutri. ``DEFAULT_CHANNEL`` sceglie lo slot
usato quando un testo non corrisponde a nessun canale.

La copia in ``vercel_bot/api/channels.py`` deve restare identica (il deploy
Vercel non include la radice del repo): lo verifica un test.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

PRIMARY = "channel_a"
SECONDARY = "channel_b"
SLOTS = (PRIMARY, SECONDARY)
_DEFAULT_NAMES = {PRIMARY: "Channel A", SECONDARY: "Channel B"}
_cache: tuple[str, dict] = ("", {})


def _config() -> dict:
    """Legge ``CHANNELS_CONFIG``; una configurazione non valida è un errore."""
    global _cache
    raw = str(os.environ.get("CHANNELS_CONFIG") or "").strip()
    if not raw:
        return {}
    if raw == _cache[0]:
        return _cache[1]
    try:
        text = raw if raw.startswith("{") else Path(raw).read_text(encoding="utf-8")
        data = json.loads(text)
    except (OSError, ValueError) as exc:
        raise RuntimeError("CHANNELS_CONFIG non valido: atteso JSON o percorso a un file JSON.") from exc
    if not isinstance(data, dict):
        raise RuntimeError("CHANNELS_CONFIG non valido: atteso un oggetto JSON.")
    _cache = (raw, data)
    return data


def profile(slot: str) -> dict:
    value = _config().get(slot)
    return value if isinstance(value, dict) else {}


def name(slot: str) -> str:
    """Nome pubblico del canale."""
    slot = slot if slot in SLOTS else default_slot()
    return str(profile(slot).get("name") or "").strip() or _DEFAULT_NAMES[slot]


def A() -> str:  # noqa: N802 - forma breve usata nelle f-string
    return name(PRIMARY)


def B() -> str:  # noqa: N802
    return name(SECONDARY)


def default_slot() -> str:
    raw = str(os.environ.get("DEFAULT_CHANNEL") or "").strip().lower()
    return raw if raw in SLOTS else PRIMARY


def terms(slot: str) -> tuple[str, ...]:
    """Tutte le forme minuscole che identificano lo slot (id, nome, alias)."""
    aliases = profile(slot).get("aliases")
    values = [slot, slot.replace("_", " "), name(slot), *(aliases if isinstance(aliases, list) else [])]
    return tuple(dict.fromkeys(str(v).strip().lower() for v in values if str(v).strip()))


def mentions(value: object, slot: str) -> bool:
    """True se il testo cita il canale (confronto a parola intera sui bordi)."""
    text = str(value or "").lower()
    return any(re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", text) for t in terms(slot))


def is_b(value: object) -> bool:
    return mentions(value, SECONDARY)


def key(value: object, default: str | None = None) -> str:
    """Slot del canale citato in ``value``; altrimenti ``default``."""
    if mentions(value, SECONDARY):
        return SECONDARY
    if mentions(value, PRIMARY):
        return PRIMARY
    return default if default is not None else default_slot()


def slug(slot: str) -> str:
    """Segmento URL del canale (usato negli smart link)."""
    raw = str(profile(slot).get("slug") or "").strip().lower()
    return re.sub(r"[^a-z0-9_-]+", "-", raw).strip("-") or slot


def hashtag(slot: str) -> str:
    return "#" + (re.sub(r"[^a-z0-9]+", "", name(slot).lower()) or slot.replace("_", ""))


def env_name(prefix: str, slot: str) -> str:
    """Nome della variabile ``<PREFIX>_<SLOT>`` o, se valorizzata, ``<PREFIX>_<env_suffix>``."""
    canonical = f"{prefix}_{slot.upper()}"
    suffix = str(profile(slot).get("env_suffix") or "").strip().upper()
    if suffix and not str(os.environ.get(canonical) or "").strip():
        return f"{prefix}_{suffix}"
    return canonical


def env(prefix: str, slot: str) -> str:
    return str(os.environ.get(env_name(prefix, slot)) or "").strip()


def buffer_token(slot: str) -> str:
    """Token Buffer: il canale principale usa ``BUFFER_API_TOKEN``."""
    if slot != SECONDARY:
        return str(os.environ.get("BUFFER_API_TOKEN") or "").strip()
    token = str(os.environ.get("BUFFER_API_TOKEN_CHANNEL_B") or "").strip()
    suffix = str(profile(slot).get("env_suffix") or "").strip().upper()
    if not token and suffix:
        token = str(os.environ.get(f"BUFFER_API_{suffix}") or "").strip()
    return token


def render(text: str) -> str:
    """Sostituisce i segnaposto ``{{channel_a}}``, ``{{channel_b}}``, ``{{author}}``."""
    author = str(os.environ.get("AUTHOR_NAME") or "").strip() or "the label manager"
    return (
        str(text)
        .replace("{{channel_a}}", name(PRIMARY))
        .replace("{{channel_b}}", name(SECONDARY))
        .replace("{{author}}", author)
    )
