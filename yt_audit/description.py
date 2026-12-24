"""Utility condivise per normalizzare le descrizioni YouTube.

Un unico punto di verita per:
- rimozione dei caratteri che YouTube rifiuta (< e >);
- preservazione dei link presenti nella descrizione originale;
- disclosure AI idempotente;
- rispetto del limite massimo (5000 caratteri).

Le funzioni sono pure e senza dipendenze esterne, cosi da poter essere
riutilizzate sia dal flusso di upload (main.py) sia dagli script di audit/apply.
"""

import re

MAX_DESCRIPTION_CHARS = 4800  # prudente: margine sotto il limite YouTube (5000)

AI_DISCLOSURE_NOTE = (
    "⚠️ Contenuto audio/visivo creato con strumenti di intelligenza artificiale (AI)."
)

AI_DISCLOSURE_MARKERS = (
    "creato con ia",
    "creato con ai",
    "ai-generated",
    "strumenti di ia",
    "strumenti di intelligenza artificiale",
)

URL_RE = re.compile(r"https?://[^\s<>\"')]+")

# TLD riconosciuti per i domini nudi senza schema. Senza allowlist anche
# parole legittime come "Sig.Rossi" o nomi file come "Cover file.jpg" venivano
# scambiati per URL e rimossi dal testo.
_KNOWN_TLDS = (
    "com", "org", "net", "edu", "gov", "mil", "int", "info", "biz", "name",
    "io", "ai", "app", "dev", "cloud", "site", "online", "store", "shop",
    "xyz", "link", "live", "music", "fm", "tv", "me", "co", "ly", "gg",
    "to", "cc", "ws", "it", "eu", "uk", "de", "fr", "es", "nl", "be", "ch",
    "at", "se", "no", "dk", "fi", "pl", "pt", "gr", "ie", "cz", "ro", "hu",
    "ru", "ua", "tr", "il", "in", "jp", "cn", "kr", "au", "nz", "ca", "us",
    "mx", "br", "ar", "cl", "za", "ng", "ke", "ae", "sa",
)
_TLD_ALT = "|".join(sorted(_KNOWN_TLDS, key=len, reverse=True))
_IPV4_OCTET = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"

# Per strip_new_urls: schema opzionale e case-insensitive, così vengono visti
# anche "HTTPS://...", i domini nudi "www.esempio/x" e "esempio/x", e gli IP
# nudi. Un host senza schema conta come link solo con un TLD noto oppure con una
# porta o un path: così "Sig.Rossi" e "file.jpg" restano testo normale.
# Le label accettano lettere Unicode e underscore ([\w-]) così "caffè.example.com"
# viene riconosciuto per intero.
# Il lookbehind `(?<![\w.-])` fa partire il match solo all'inizio di un token:
# senza, su input come "a.a.a..." la regex riprova da ogni posizione interna e
# il costo diventa quadratico (ReDoS su descrizioni non fidate).
_LINK_RE = re.compile(
    r"(?:https?://|www\.)[^\s<>\"')]+"
    rf"|(?<![\d.]){_IPV4_OCTET}(?:\.{_IPV4_OCTET}){{3}}"
    r"(?::\d{1,5})?(?:/[^\s<>\"')]*)?(?![\d.])"
    rf"|(?<![\w.-])(?:[\w-]+\.)+(?:{_TLD_ALT})(?![\w-])(?::\d{{1,5}})?(?:/[^\s<>\"')]*)?"
    r"|(?<![\w.-])(?:[\w-]+\.)+[a-z]{2,}(?::\d{1,5}(?:/[^\s<>\"')]*)?|/[^\s<>\"')]*)",
    re.IGNORECASE,
)

_URL_TERMINATORS = frozenset(" \t\r\n<>\"')]}.,;:!?")


def _trim_url(url: str) -> str:
    """Toglie la punteggiatura finale che il regex può aver catturato insieme all'URL."""
    return str(url or "").rstrip("".join(_URL_TERMINATORS))


def strip_new_urls(text, original_description="") -> str:
    """Rimuove i link che non erano già nella descrizione originale.

    In modalità conformità l'AI non deve introdurre URL nuovi: i link già
    presenti restano, quelli inventati vengono tolti. Il confronto ignora la
    punteggiatura finale, così un link originale seguito da una virgola resta.
    """
    allowed = {_trim_url(u) for u in _LINK_RE.findall(str(original_description or ""))}
    return _LINK_RE.sub(
        lambda m: m.group(0) if _trim_url(m.group(0)) in allowed else "",
        str(text or ""),
    )


def _url_present(body: str, url: str) -> bool:
    """True se ``url`` compare in ``body`` come link completo, non come prefisso di un URL piu lungo."""
    start = 0
    while True:
        idx = body.find(url, start)
        if idx == -1:
            return False
        end = idx + len(url)
        if end >= len(body) or body[end] in _URL_TERMINATORS:
            return True
        start = idx + 1


def has_ai_disclosure(text) -> bool:
    """True se il testo contiene gia una disclosure AI riconosciuta."""
    low = str(text or "").lower()
    return any(marker in low for marker in AI_DISCLOSURE_MARKERS)


def sanitize_youtube_description(
    description,
    original_description="",
    *,
    ensure_ai_disclosure: bool = False,
    preserve_links: bool = True,
    max_chars: int = MAX_DESCRIPTION_CHARS,
) -> str:
    """Normalizza una descrizione YouTube in modo coerente e idempotente.

    - rimuove i caratteri ``<``/``>`` non accettati dall'API;
    - se ``ensure_ai_disclosure`` e attivo e la disclosure manca, la aggiunge;
    - se ``preserve_links`` e attivo, reintegra i link presenti in
      ``original_description`` ma assenti nella nuova descrizione;
    - tronca il risultato a ``max_chars`` (default 5000) riservando spazio
      a disclosure e link, che non vengono mai persi se c'e spazio;
    - con ``ensure_ai_disclosure`` attivo la disclosure resta presente anche
      quando un blocco di link molto grande satura il limite e farebbe
      scartare il corpo originale che la conteneva.
    """
    try:
        limit = int(max_chars)
    except (TypeError, ValueError):
        limit = MAX_DESCRIPTION_CHARS
    limit = max(1, limit)
    text = re.sub(r"[<>]", "", str(description or "")).strip()
    separator = "\n\n" if text else ""

    orig_urls = (
        list(dict.fromkeys(URL_RE.findall(str(original_description or ""))))
        if preserve_links
        else []
    )

    # Il corpo viene accorciato per fare spazio a disclosure e link: i link
    # "mancanti" vanno quindi ricalcolati sul corpo effettivamente mantenuto,
    # altrimenti un URL presente nella descrizione ma oltre il taglio andrebbe
    # perso senza essere reintegrato. Il ciclo converge perche' il corpo puo'
    # solo restringersi e i link reintegrati solo aumentare.
    body = text
    suffix = ""
    for _ in range(len(orig_urls) + 2):
        blocks = []
        if ensure_ai_disclosure and not has_ai_disclosure(body):
            blocks.append(AI_DISCLOSURE_NOTE)
        missing = [url for url in orig_urls if not _url_present(body, url)]
        if missing:
            blocks.append("Links:\n" + "\n".join(missing))
        new_suffix = "\n\n".join(blocks)
        sep_len = len(separator) if new_suffix else 0
        max_body = max(0, limit - len(new_suffix) - sep_len)
        new_body = text[:max_body].rstrip() if max_body else ""
        if new_body == body and new_suffix == suffix:
            break
        body, suffix = new_body, new_suffix

    if body and suffix:
        result = f"{body}{separator}{suffix}"
    else:
        result = body or suffix
    result = result[:limit]

    # Compliance guard: un blocco "Links:" piu lungo del limite puo azzerare il
    # corpo e con esso una disclosure gia presente. La disclosure AI non deve
    # mai sparire quando richiesta.

    if ensure_ai_disclosure and not has_ai_disclosure(result):
        note = AI_DISCLOSURE_NOTE
        if len(note) >= limit:
            return note[:limit]
        room = limit - len(note) - len(separator)
        prefix = result[:max(0, room)].rstrip()
        result = f"{prefix}{separator}{note}" if prefix else note
    return result[:limit]
