"""Helper di pulizia testuale per l'audit dei metadati YouTube."""
import re

from youtube.text import strip_parenthetical_cues

_AI_STAGE_CUE_RE = re.compile(
    r"\(\s*(?:regia|cue|voce|voice|intro|outro|beat|drop|sfx|spoken|whisper|synth|fade)\b[^()]*\)",
    re.IGNORECASE,
)


def sanitize_rules(rules, max_items=7, max_len=160):
    """Normalizza e limita le linee guida apprese."""
    cleaned = []
    for r in rules or []:
        s = re.sub(r"\s+", " ", str(r).strip())
        if s:
            cleaned.append(s[:max_len])
    return cleaned[:max_items]


def _has_unwanted_parenthetical_cues(desc: str) -> bool:
    s = str(desc or "")
    marker = re.search(r"(🎤\s*Testo\s*/\s*Lyrics\s*:|Testo\s*/\s*Lyrics\s*:)", s, flags=re.IGNORECASE)
    if marker and "(" in s[marker.start():] and ")" in s[marker.start():]:
        return True
    return bool(_AI_STAGE_CUE_RE.search(s))


def _clean_audit_description_parentheses(desc: str, original_desc: str = "") -> str:
    """Rimuove parentesi nella sezione lyrics e le note di regia AI senza toccare (AI)/(Remix)."""
    from yt_audit_common import sanitize_description

    s = str(desc or "")
    if "(" not in s:
        return sanitize_description(s, original_description=original_desc)
    marker = re.search(r"(🎤\s*Testo\s*/\s*Lyrics\s*:|Testo\s*/\s*Lyrics\s*:)", s, flags=re.IGNORECASE)
    if marker:
        idx = marker.start()
        head = _AI_STAGE_CUE_RE.sub("", s[:idx])
        tail = strip_parenthetical_cues(s[idx:])
        s = f"{head.rstrip()}\n\n{tail}".strip()
    else:
        s = _AI_STAGE_CUE_RE.sub("", s)
        s = re.sub(r"[ \t]{2,}", " ", s).strip()
    return sanitize_description(s, original_description=original_desc)
