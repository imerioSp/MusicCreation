"""Scoring e diagnostica per l'audit del catalogo YouTube.

Contiene funzioni pure usate da ``yt_catalog_audit.py`` (SEO health score,
rilevamento lingue, cannibalizzazione, opportunità) senza I/O di rete.
"""
import os
import re
from datetime import datetime, timezone
from typing import List, Optional

from core_utils import normalize_base_language
from youtube.audit_text import _has_unwanted_parenthetical_cues

PROPOSAL_COOLDOWN_DAYS = int(os.environ.get("AUDIT_PROPOSAL_COOLDOWN_DAYS", "7"))

LANG_TITLE_MARKERS = [
    ("it", ("versione italiana", "in italiano", "italian version", "italiano")),
    ("cs", ("v češtině", "v cestine", "česká verze", "ceska verze", "czech version", "in czech")),
    ("de", ("auf deutsch", "deutsche version", "in german", "german version")),
    ("es", ("versión en español", "version en espanol", "en español", "en espanol", "spanish version")),
    ("fr", ("en français", "en francais", "version française", "french version")),
    ("ro", ("versiunea în română", "versiunea in romana", "în română", "in romana")),
    ("sq", ("në shqip", "ne shqip", "shqip")),
    ("hu", ("magyarul", "magyar verzió", "magyar verzio")),
    ("pl", ("po polsku", "polska wersja", "polish version")),
    ("en", ("in english", "english version", "english lyrics")),
]


def parse_iso_duration_seconds(iso_dur):
    """Converte una durata ISO 8601 (es. PT1H2M5S) in secondi."""
    m = re.match(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", iso_dur or "")
    if not m:
        return 0
    d, h, mn, s = (int(x) if x else 0 for x in m.groups())
    return d * 86400 + h * 3600 + mn * 60 + s


def seo_health_score(v: dict) -> int:
    """Calcola un punteggio 0-100 sulla qualità/completezza SEO e configurazione del video."""
    score = 100
    desc = str(v.get("description") or "")
    tags = v.get("tags") or []
    title = str(v.get("title") or "")
    hashtags_count = len(re.findall(r"#\w+", desc))

    if len(tags) < 5:
        score -= 18
    elif len(tags) > 20:
        score -= 8

    if len(desc) < 150:
        score -= 18
    if "http" not in desc.lower():
        score -= 10
    if hashtags_count < 3 or hashtags_count > 5:
        score -= 12

    if str(v.get("category_id") or "") != "10":
        score -= 15
    if not v.get("default_language"):
        score -= 9
    if not v.get("default_audio_language"):
        score -= 9

    if len(title) < 20 or len(title) > 75:
        score -= 10
    if v.get("is_short") and "#shorts" not in title.lower() and "#shorts" not in desc.lower():
        score -= 6

    if _has_unwanted_parenthetical_cues(desc):
        score -= 8
    return max(0, min(100, score))


def proposed_seo_health_score(v: dict, prop_dict: dict) -> int:
    """Stima il SEO health score dopo l'applicazione della proposta."""
    simulated = {
        "description": prop_dict.get("new_description", ""),
        "tags": prop_dict.get("new_tags", []),
        "title": prop_dict.get("new_title", ""),
        "category_id": prop_dict.get("category_id", "10"),
        "default_language": prop_dict.get("default_language"),
        "default_audio_language": prop_dict.get("default_audio_language"),
        "is_short": v.get("is_short", False),
    }
    return seo_health_score(simulated)


def infer_expected_language(v: dict) -> Optional[str]:
    """Deduce il codice lingua ISO atteso dai marker espliciti nel titolo o nella descrizione."""
    hay = f"{v.get('title') or ''} {str(v.get('description') or '')[:200]}".lower()
    for code, markers in LANG_TITLE_MARKERS:
        if any(m in hay for m in markers):
            return code
    return None


def detect_language_mismatch(v: dict) -> Optional[str]:
    """Segnala se default_language/default_audio_language sono incoerenti con il titolo."""
    expected = infer_expected_language(v)
    if not expected:
        return None
    dl = normalize_base_language(v.get("default_language"))
    dal = normalize_base_language(v.get("default_audio_language"))
    if (dl and dl != expected) or (dal and dal != expected) or (not dl and not dal):
        return f"lang_mismatch:atteso={expected}(attuale={dl or '-'}/{dal or '-'})"
    return None


def is_sleeping_gem(v: dict) -> bool:
    """Video/Short con buon engagement (>=4% su >=30 views) ma bassa trazione giornaliera (<5 views/gg)."""
    if not isinstance(v, dict):
        return False
    try:
        views = int(v.get("views") or 0)
        eng = float(v.get("engagement_rate") or 0.0)
        vpd = float(v.get("views_per_day") or 0.0)
    except (TypeError, ValueError):
        return False
    return views >= 30 and eng >= 0.04 and 0.0 < vpd < 5.0


def _norm_cannib_title(title: str) -> str:
    s = str(title or "").lower()
    s = re.sub(r"#\w+", " ", s)
    s = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", s)
    s = re.sub(r"[^a-z0-9àèéìòùčřšžýáíéůäöüßñç]+", " ", s)
    tokens = [t for t in s.split() if t not in ("ai", "cover", "remix", "official", "audio", "video", "music", "version", "versione")]
    return " ".join(tokens[:6]).strip()


def annotate_catalog_diagnostics(catalog: List[dict]) -> dict:
    """Arricchisce ogni video pubblico con ``diagnostic_flags``.

    - sleeping_gem: alto engagement ma basse views/giorno
    - lang_mismatch: incoerenza lingua titolo/metadati
    - cannibalization: titolo sovrapposto ad un altro video stesso canale & formato
    """
    groups: dict[tuple[str, bool, str], List[dict]] = {}
    for v in catalog:
        if v.get("privacy_status") != "public":
            continue
        key_title = _norm_cannib_title(v.get("title", ""))
        if len(key_title) >= 6:
            groups.setdefault((str(v.get("channel") or ""), bool(v.get("is_short")), key_title), []).append(v)

    stats = {"sleeping_gems": 0, "lang_mismatches": 0, "cannibalized": 0}
    for v in catalog:
        flags: List[str] = []
        if is_sleeping_gem(v):
            flags.append("sleeping_gem")
            stats["sleeping_gems"] += 1
        lm = detect_language_mismatch(v)
        if lm:
            flags.append(lm)
            stats["lang_mismatches"] += 1
        v["diagnostic_flags"] = flags

    for _, members in groups.items():
        if len(members) < 2:
            continue
        members.sort(key=lambda x: (float(x.get("views_per_day") or 0.0), int(x.get("views") or 0)), reverse=True)
        leader = members[0]
        for dup in members[1:]:
            dup.setdefault("diagnostic_flags", []).append(f"cannibalization:vs_{leader.get('video_id')}")
            stats["cannibalized"] += 1

    return stats


def opportunity_score(v):
    """Priorità di intervento SEO: video privati e metadati deboli valgono di più.

    Accetta cataloghi parziali/sintetici: i campi mancanti o non numerici non
    devono sollevare ``KeyError``/``TypeError`` durante la prioritizzazione.
    """
    if not isinstance(v, dict):
        return -1
    privacy = str(v.get("privacy_status") or "public").lower()
    if privacy not in ("public", "private"):
        return -1
    score = 500.0 if privacy == "private" else 0.0
    if privacy == "private" and (v.get("auto_scheduled_label") or v.get("publish_at")):
        score += 50.0
    desc = str(v.get("description") or "")
    hashtags_count = len(re.findall(r"#\w+", desc))
    tags = v.get("tags") or []
    if not isinstance(tags, list):
        tags = [tags]
    if len(tags) < 5:
        score += 25
    if len(desc) < 150:
        score += 25
    if hashtags_count == 0 or hashtags_count > 5:
        score += 15
    if "http" not in desc.lower():
        score += 10
    if str(v.get("category_id") or "") != "10":
        score += 20
    if not v.get("default_language") or not v.get("default_audio_language"):
        score += 15
    title = str(v.get("title") or "")
    if len(title) < 20 or len(title) > 75:
        score += 15
    try:
        views = int(v.get("views") or 0)
    except (TypeError, ValueError):
        views = 0
    if 100 <= views <= 50000:
        score += 15
    if not v.get("is_short"):
        score += 10
    if _has_unwanted_parenthetical_cues(desc):
        score += 12
    flags = v.get("diagnostic_flags") or []
    if "sleeping_gem" in flags or is_sleeping_gem(v):
        score += 18
    if "low_ctr_high_retention" in flags:
        score += 22
    if any(str(f).startswith("lang_mismatch") for f in flags) or detect_language_mismatch(v):
        score += 20
    if any(str(f).startswith("cannibalization") for f in flags):
        score += 12
    return score


def channel_seo_health_score(ch_meta: dict) -> int:
    """Calcola un punteggio SEO 0-100 per i metadati del canale YouTube."""
    score = 100
    desc = str(ch_meta.get("description") or "").strip()
    kw_raw = str(ch_meta.get("keywords") or "").strip()
    kw_tokens = re.findall(r'"[^"]+"|\S+', kw_raw)

    if len(desc) < 120:
        score -= 30
    elif len(desc) < 300:
        score -= 15
    elif len(desc) > 1000:
        score -= 10

    if len(kw_tokens) == 0:
        score -= 25
    elif len(kw_tokens) < 8:
        score -= 15

    if not ch_meta.get("default_language"):
        score -= 10
    if not ch_meta.get("country"):
        score -= 10
    if not ch_meta.get("unsubscribed_trailer"):
        score -= 15

    return max(0, min(100, score))


def _exact_days_since(iso_str: str) -> float:
    if not iso_str:
        return 999.0
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0)
    except Exception:
        return 999.0


def get_recently_proposed_video_ids(proposals: list, cooldown_days: int = PROPOSAL_COOLDOWN_DAYS) -> set[str]:
    """Restituisce i video_id già proposti negli ultimi cooldown_days giorni o ancora pending."""
    blocked = set()
    for p in proposals or []:
        if not isinstance(p, dict) or p.get("kind") == "channel_meta":
            continue
        vid = str(p.get("video_id") or "").strip()
        if not vid:
            continue
        if p.get("status") == "pending" or _exact_days_since(p.get("created_at", "")) < float(cooldown_days):
            blocked.add(vid)
    return blocked
