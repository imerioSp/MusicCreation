"""Mappature tra i valori del repo e le opzioni del DB Notion «Metadati Video».

Il DB Notion usa i nomi visualizzati dei canali, il repo usa
slug tecnici (``channel_a``, ``channel_b``). Qui la mappatura esplicita, unica fonte
per adapter Python, script e test: mai un confronto testuale sparso nel codice.

Nessun valore di questo modulo dipende da un token o da una chiamata di rete.
"""
from __future__ import annotations

import channels
from typing import Any

# Canale: slug repo <-> opzione select Notion.
CHANNEL_TO_NOTION: dict[str, str] = {
    "channel_a": channels.A(),
    "channel_b": channels.B(),
}
NOTION_TO_CHANNEL: dict[str, str] = {
    channels.A().lower(): "channel_a",
    channels.B().lower(): "channel_b",
}

# Lingua: codice repo <-> opzione select Notion.
LANGUAGE_TO_NOTION: dict[str, str] = {
    "it": "IT",
    "en": "EN",
    "de": "DE",
    "multi": "MULTI",
}

# Stato pubblicazione (schema v2) <-> stato operativo del repo.
PUBLISH_STATUS_OPTIONS: tuple[str, ...] = (
    "Bozza",
    "Proposto",
    "Approvato",
    "Programmato",
    "Pubblicato",
    "Fallito",
)

# Stato monetizzazione (status Notion).
MONETIZATION_OPTIONS: tuple[str, ...] = ("Da verificare", "Attiva", "Disattivata")


def _clean(value: Any) -> str:
    return str(value or "").strip()


def channel_to_notion(channel: Any) -> str:
    """Slug canale del repo -> nome opzione Notion (default: canale principale)."""
    raw = _clean(channel).lower()
    return CHANNEL_TO_NOTION.get(raw) or CHANNEL_TO_NOTION[channels.key(raw, "channel_a")]


def notion_to_channel(value: Any) -> str:
    """Nome opzione Notion -> slug canale del repo (default: canale principale)."""
    raw = _clean(value).lower()
    return NOTION_TO_CHANNEL.get(raw) or channels.key(raw, "channel_a")


def channel_from_artist(artist: Any) -> str:
    """Deduce lo slug canale dal campo ``artist`` delle proposte Drive."""
    blob = _clean(artist).lower()
    if channels.is_b(blob) or "phonk" in blob:
        return "channel_b"
    return "channel_a"


def language_to_notion(value: Any) -> str:
    """Codice lingua -> opzione Notion; ``MULTI`` se sconosciuta."""
    raw = _clean(value).lower()
    if raw in LANGUAGE_TO_NOTION:
        return LANGUAGE_TO_NOTION[raw]
    if raw in {v.lower() for v in LANGUAGE_TO_NOTION.values()}:
        return raw.upper()
    return "MULTI"


def publish_status_for(
    proposal_status: Any,
    outcomes: dict[str, Any] | None = None,
) -> str:
    """Stato Notion «Stato Pubblicazione» da stato proposta + esiti piattaforma.

    Regole:
    - proposta pending -> Proposto;
    - esiti tutti OK -> Pubblicato;
    - esiti misti (almeno uno OK) -> Pubblicato, il dettaglio resta nelle Note;
    - esiti tutti KO -> Fallito;
    - proposta saltata -> Bozza;
    - stati espliciti approvati/programmati restano tali.
    """
    status = _clean(proposal_status).lower()
    if status == "pending":
        return "Proposto"
    if status == "skipped":
        return "Bozza"
    if status in ("approved", "approvato"):
        return "Approvato"
    if status in ("scheduled", "programmato"):
        return "Programmato"

    values = [str(v or "") for v in (outcomes or {}).values()]
    if values:
        ok = [v for v in values if v.startswith("OK")]
        if ok and len(ok) == len(values):
            return "Pubblicato"
        if ok:
            return "Pubblicato"
        return "Fallito"

    if status in ("applied", "partial", "pubblicato", "published"):
        return "Pubblicato"
    if status in ("error", "failed", "fallito"):
        return "Fallito"
    return "Bozza"


def monetization_to_notion(value: Any) -> str:
    """Stato monetizzazione -> opzione Notion (default ``Da verificare``)."""
    raw = _clean(value).lower()
    if raw in ("attiva", "active", "enabled", "on"):
        return "Attiva"
    if raw in ("disattivata", "disabled", "off", "inactive"):
        return "Disattivata"
    return "Da verificare"


def build_record_name(channel: Any, when: Any, title: Any) -> str:
    """Nome leggibile e stabile-ish: ``<canale>-<data>-<slug>``."""
    import re

    date_part = _clean(when)[:10] or "0000-00-00"
    slug = re.sub(r"[^a-z0-9]+", "-", _clean(title).lower()).strip("-")[:48]
    return f"{_clean(channel) or 'channel_a'}-{date_part}-{slug or 'video'}"
