"""Wrapper retrocompatibile per le utility delle descrizioni YouTube.

L'implementazione vive in :mod:`yt_audit.description`; questo modulo root è
mantenuto intenzionalmente per preservare gli import storici
``from yt_description import ...`` usati da test, script e tooling esistenti.
Non accorparlo né rimuoverlo senza aggiornare tutti i riferimenti.
"""

from yt_audit.description import *  # noqa: F401,F403
from yt_audit.description import (  # noqa: F401
    AI_DISCLOSURE_MARKERS,
    AI_DISCLOSURE_NOTE,
    MAX_DESCRIPTION_CHARS,
    URL_RE,
    _url_present,
    has_ai_disclosure,
    sanitize_youtube_description,
)
