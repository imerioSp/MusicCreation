"""Wrapper retrocompatibile per gli helper condivisi del catalogo YouTube.

L'implementazione vive in :mod:`yt_audit.common`; questo modulo root è
mantenuto intenzionalmente per preservare gli import storici
``import yt_audit_common as yac`` usati da entrypoint, workflow e test.
Non accorparlo né rimuoverlo senza aggiornare tutti i riferimenti.
"""

from yt_audit.common import *  # noqa: F401,F403
from yt_audit.common import (  # noqa: F401
    HISTORY_FILE,
    PREVIEWS_DIR,
    PROMPTS_FILE,
    PROPOSALS_FILE,
    build_schedule_empty_html,
    build_schedule_error_html,
    build_schedule_proposal_html,
    build_schedule_result_html,
    days_since,
    is_youtube_short,
    parse_iso8601_duration_seconds,
    get_youtube_service,
    load_json,
    sanitize_description,
    sanitize_tags,
    sanitize_title,
    sanitize_youtube_description,
    save_json,
    send_telegram_html,
    telegram_credentials,
    tg_post_safe,
    youtube_artist_label,
)
