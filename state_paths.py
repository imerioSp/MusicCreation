"""Percorsi centralizzati per i file JSON di stato runtime.

I file di stato restano nella radice del repository per compatibilità: senza
``STATE_DIR`` :func:`state_path` restituisce il nome invariato. Impostando
``STATE_DIR`` (es. ``STATE_DIR=state``) tutti i moduli risolvono i percorsi
nella cartella indicata, così la futura migrazione a ``state/`` non richiederà
modifiche ai singoli file.

Scelta di progetto attuale: la migrazione a ``state/`` è intenzionalmente
rinviata e il default resta la radice; nessun workflow imposta ``STATE_DIR``.
"""

from __future__ import annotations

import os
from pathlib import Path

STATE_DIR_ENV = "STATE_DIR"
DEFAULT_STATE_DIR = ""

# Nomi canonici (basename) di tutti i JSON di stato/log presenti in radice.
STATE_FILE_NAMES = frozenset(
    {
        "ai_quality_history.json",
        "ai_usage_log.json",
        "bot_command_usage.json",
        "curator_blacklist.json",
        "curators_history.json",
        "distrokid_processed.json",
        "gmail_digest_checkpoint.json",
        "gmail_prompts.json",
        "history.json",
        "opencode_review_proposals.json",
        "opencode_review_state.json",
        "pending_comment_replies.json",
        "pending_emails.json",
        "pending_unsubscribes.json",
        "prompts.json",
        "scheduler_profile.json",
        "seen_comments.json",
        "social_audit_prompts.json",
        "social_audit_proposals.json",
        "subscriptions.json",
        "drive_social_history.json",
        "drive_social_proposals.json",
        "scheduled_posts_queue.json",
        "translation_quality_history.json",
        "yt_audit_history.json",
        "yt_audit_prompts.json",
        "yt_audit_proposals.json",
        "yt_launch_checks.json",
        "yt_playlist_proposals.json",
        "yt_schedule_proposals.json",
    }
)


def get_state_dir() -> Path:
    """Restituisce la cartella di stato configurata (``Path('.')`` se assente).

    La variabile d'ambiente viene letta a ogni chiamata, così i moduli possono
    essere ricaricati nei test senza cache globale.
    """
    raw = os.environ.get(STATE_DIR_ENV, DEFAULT_STATE_DIR)
    raw = str(raw or "").strip()
    return Path(raw) if raw else Path(".")


def state_path(filename: str | os.PathLike) -> str:
    """Risolve ``filename`` nella cartella di stato, preservando il default in radice.

    Senza ``STATE_DIR`` (o con valore vuoto/``.``) restituisce il nome invariato
    per mantenere i percorsi storici relativi alla radice del repository.
    """
    name = str(filename or "").strip()
    if not name:
        raise ValueError("filename non può essere vuoto")
    directory = get_state_dir()
    if str(directory) in ("", "."):
        return name
    return str(directory / name)


def is_state_file(filename: str | os.PathLike) -> bool:
    """True se il basename di ``filename`` è un JSON di stato runtime noto."""
    return Path(str(filename or "")).name in STATE_FILE_NAMES


# Le costanti ``*_FILE`` si risolvono a ogni accesso, così STATE_DIR impostato dopo l'import vale.
_FILE_CONSTANTS = {
    "DRIVE_SOCIAL_HISTORY_FILE": "drive_social_history.json",
    "DRIVE_SOCIAL_PROPOSALS_FILE": "drive_social_proposals.json",
    "SCHEDULED_POSTS_QUEUE_FILE": "scheduled_posts_queue.json",
    "TRANSLATION_QUALITY_HISTORY_FILE": "translation_quality_history.json",
    "AI_QUALITY_HISTORY_FILE": "ai_quality_history.json",
    "AI_USAGE_LOG_FILE": "ai_usage_log.json",
    "BOT_COMMAND_USAGE_FILE": "bot_command_usage.json",
    "CURATOR_BLACKLIST_FILE": "curator_blacklist.json",
    "CURATORS_HISTORY_FILE": "curators_history.json",
    "DISTROKID_PROCESSED_FILE": "distrokid_processed.json",
    "GMAIL_DIGEST_CHECKPOINT_FILE": "gmail_digest_checkpoint.json",
    "GMAIL_PROMPTS_FILE": "gmail_prompts.json",
    "HISTORY_FILE": "history.json",
    "OPENCODE_REVIEW_PROPOSALS_FILE": "opencode_review_proposals.json",
    "OPENCODE_REVIEW_STATE_FILE": "opencode_review_state.json",
    "PENDING_COMMENT_REPLIES_FILE": "pending_comment_replies.json",
    "PENDING_EMAILS_FILE": "pending_emails.json",
    "PENDING_UNSUBSCRIBES_FILE": "pending_unsubscribes.json",
    "PROMPTS_FILE": "prompts.json",
    "SCHEDULER_PROFILE_FILE": "scheduler_profile.json",
    "SEEN_COMMENTS_FILE": "seen_comments.json",
    "SOCIAL_AUDIT_PROMPTS_FILE": "social_audit_prompts.json",
    "SOCIAL_AUDIT_PROPOSALS_FILE": "social_audit_proposals.json",
    "SUBSCRIPTIONS_FILE": "subscriptions.json",
    "YT_AUDIT_HISTORY_FILE": "yt_audit_history.json",
    "YT_AUDIT_PROMPTS_FILE": "yt_audit_prompts.json",
    "YT_AUDIT_PROPOSALS_FILE": "yt_audit_proposals.json",
    "YT_LAUNCH_CHECKS_FILE": "yt_launch_checks.json",
    "YT_PLAYLIST_PROPOSALS_FILE": "yt_playlist_proposals.json",
    "YT_SCHEDULE_PROPOSALS_FILE": "yt_schedule_proposals.json",
}


def __getattr__(name: str):
    if name == "STATE_FILES":
        # Mappa logica (stem -> path) utile per test e future migrazioni.
        return {value[:-5]: state_path(value) for value in _FILE_CONSTANTS.values()}
    if name in _FILE_CONSTANTS:
        return state_path(_FILE_CONSTANTS[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
