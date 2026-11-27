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

MAX_DESCRIPTION_CHARS = 5000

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


def has_ai_disclosure(text) -> bool:
    """True se il testo contiene gia una disclosure AI riconosciuta."""
    low = str(text or "").lower()
    return any(marker in low for marker in AI_DISCLOSURE_MARKERS)


def _missing_links(text: str, original_description: str) -> list[str]:
    if not original_description:
        return []
    orig_urls = list(dict.fromkeys(URL_RE.findall(str(original_description))))
    return [url for url in orig_urls if url not in text]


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
    limit = max(1, int(max_chars or MAX_DESCRIPTION_CHARS))
    text = re.sub(r"[<>]", "", str(description or "")).strip()

    suffix_blocks = []
    if ensure_ai_disclosure and not has_ai_disclosure(text):
        suffix_blocks.append(AI_DISCLOSURE_NOTE)
    if preserve_links:
        missing = _missing_links(text, original_description)
        if missing:
            suffix_blocks.append("Links:\n" + "\n".join(missing))

    suffix = "\n\n".join(suffix_blocks)
    if not suffix:
        return text[:limit]

    separator = "\n\n" if text else ""
    max_body = max(0, limit - len(suffix) - len(separator))
    body = text[:max_body].rstrip() if max_body else ""
    result = f"{body}{separator}{suffix}" if body else suffix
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
