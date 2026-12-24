"""Helper testuali e di formattazione condivisi per YouTube.

Raccoglie funzioni pure (senza I/O) usate da ``main.py``, ``yt_catalog_audit.py``
e ``yt_catalog_apply.py`` per evitare duplicazioni.
"""
import channels
import re

MARKET_LANG_CODES = {
    "italian": "it",
    "italy": "it",
    "it": "it",
    "czech": "cs",
    "cs": "cs",
    "german": "de",
    "de": "de",
    "french": "fr",
    "fr": "fr",
    "spanish": "es",
    "es": "es",
    "polish": "pl",
    "pl": "pl",
    "greek": "el",
    "el": "el",
    "albanian": "sq",
    "sq": "sq",
    "romanian": "ro",
    "ro": "ro",
    "english": "en",
    "en": "en",
}


def resolve_lang_code(market: str) -> str:
    """Risolve il codice lingua ISO da un nome mercato, confrontando parole intere."""
    tokens = set(re.findall(r"[a-z]+", str(market or "Italian").lower()))
    for key, code in MARKET_LANG_CODES.items():
        if key in tokens:
            return code
    return "it"


def format_yt_tags_500(tags, max_total_chars: int = 490, max_count: int = 25) -> list[str]:
    """Filtra e limita i tag rispettando il tetto YouTube di 500 caratteri totali."""
    out = []
    seen = set()
    used = 0
    for raw in tags or []:
        t = re.sub(r"[<>]", "", str(raw or "").lstrip("#")).strip()
        t = re.sub(r"\s+", " ", t)
        if not t:
            continue
        key = t.lower()
        if key in seen:
            continue
        cost = len(t) + (2 if " " in t else 0) + (1 if out else 0)
        if used + cost > max_total_chars:
            continue
        seen.add(key)
        out.append(t)
        used += cost
        if len(out) >= max_count:
            break
    return out


def strip_angle_brackets(text) -> str:
    """Rimuove i caratteri "<" e ">" non accettati da YouTube in titoli/descrizioni."""
    return re.sub(r"[<>]", "", str(text or ""))


def extract_lyrics_text(full_lyrics_blob: str) -> str:
    """Estrae la parte lyrics dal blob generato da Gemini."""
    raw = str(full_lyrics_blob or "")
    marker = "=== GEMINI LYRICS & ARRANGEMENT ==="
    if marker in raw:
        raw = raw.split(marker, 1)[1]
    return raw.strip()


def format_mm_ss(seconds: float) -> str:
    """Formatta una durata in secondi come ``m:ss`` oppure ``h:mm:ss``."""
    sec = max(0, int(round(seconds)))
    mins, rem = divmod(sec, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs}:{mins:02d}:{rem:02d}"
    return f"{mins}:{rem:02d}"


def strip_parenthetical_cues(text: str) -> str:
    """Rimuove le indicazioni tra parentesi (...) preservando linee vuote e tag [sezione]."""
    raw = str(text or "")
    if "(" not in raw:
        return raw.strip()
    out_lines = []
    for line in raw.splitlines():
        cleaned = re.sub(r"\([^()]*\)", "", line)
        for _ in range(3):
            prev = cleaned
            cleaned = re.sub(r"\([^()]*\)", "", cleaned)
            if cleaned == prev:
                break
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
        if cleaned or not line.strip():
            out_lines.append(cleaned)
    text_out = "\n".join(out_lines)
    text_out = re.sub(r"\n{3,}", "\n\n", text_out)
    return text_out.strip()


def format_channel_keywords(keywords, max_chars: int = 480) -> str:
    """Formatta le keyword canale YouTube racchiudendo tra virgolette le frasi composte."""
    parts = []
    seen = set()
    used = 0
    for raw in keywords or []:
        kw = re.sub(r'["<>#]', "", str(raw or "")).strip()
        kw = re.sub(r"\s+", " ", kw)
        if not kw or kw.lower() in seen:
            continue
        token = f'"{kw}"' if " " in kw else kw
        add_len = len(token) + (1 if parts else 0)
        if used + add_len > max_chars:
            continue
        seen.add(kw.lower())
        parts.append(token)
        used += add_len
    return " ".join(parts)


def build_end_cta_block(song_data: dict, channel_label: str, is_short: bool, related_url: str = "") -> str:
    """Genera un blocco finale stile end-screen/card testuale con link e invito all'iscrizione."""
    lines = []
    if related_url:
        lbl = "Ascolta il brano completo (16:9)" if is_short else "Guarda anche la clip Short"
        lines.append(f"👉 {lbl}: {related_url}")
    if channels.is_b(channel_label):
        lines.append(f"🔥 Altri brani Phonk & Funk su {channels.B()} — iscriviti per non perdere il prossimo drop!")
    else:
        lines.append(f"🎵 Altre tracce e versioni su {channels.A()} — iscriviti e lascia un commento!")
    return "\n".join(lines)
