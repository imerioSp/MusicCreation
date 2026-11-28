"""Wrapper retrocompatibile per le utility delle descrizioni YouTube.

L'implementazione vive in :mod:`yt_audit.description`; questo modulo mantiene
gli import storici ``from yt_description import ...``.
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
