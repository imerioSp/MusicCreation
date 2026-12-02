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


AI_QUALITY_HISTORY_FILE = state_path("ai_quality_history.json")
AI_USAGE_LOG_FILE = state_path("ai_usage_log.json")
BOT_COMMAND_USAGE_FILE = state_path("bot_command_usage.json")
CURATOR_BLACKLIST_FILE = state_path("curator_blacklist.json")
CURATORS_HISTORY_FILE = state_path("curators_history.json")
DISTROKID_PROCESSED_FILE = state_path("distrokid_processed.json")
GMAIL_PROMPTS_FILE = state_path("gmail_prompts.json")
HISTORY_FILE = state_path("history.json")
OPENCODE_REVIEW_PROPOSALS_FILE = state_path("opencode_review_proposals.json")
OPENCODE_REVIEW_STATE_FILE = state_path("opencode_review_state.json")
PENDING_COMMENT_REPLIES_FILE = state_path("pending_comment_replies.json")
PENDING_EMAILS_FILE = state_path("pending_emails.json")
PENDING_UNSUBSCRIBES_FILE = state_path("pending_unsubscribes.json")
PROMPTS_FILE = state_path("prompts.json")
SCHEDULER_PROFILE_FILE = state_path("scheduler_profile.json")
SEEN_COMMENTS_FILE = state_path("seen_comments.json")
SOCIAL_AUDIT_PROMPTS_FILE = state_path("social_audit_prompts.json")
SOCIAL_AUDIT_PROPOSALS_FILE = state_path("social_audit_proposals.json")
SUBSCRIPTIONS_FILE = state_path("subscriptions.json")
YT_AUDIT_HISTORY_FILE = state_path("yt_audit_history.json")
YT_AUDIT_PROMPTS_FILE = state_path("yt_audit_prompts.json")
YT_AUDIT_PROPOSALS_FILE = state_path("yt_audit_proposals.json")
YT_LAUNCH_CHECKS_FILE = state_path("yt_launch_checks.json")
YT_PLAYLIST_PROPOSALS_FILE = state_path("yt_playlist_proposals.json")
YT_SCHEDULE_PROPOSALS_FILE = state_path("yt_schedule_proposals.json")

# Mappa logica (stem -> path) utile per test e future migrazioni.
STATE_FILES = {
    "ai_quality_history": AI_QUALITY_HISTORY_FILE,
    "ai_usage_log": AI_USAGE_LOG_FILE,
    "bot_command_usage": BOT_COMMAND_USAGE_FILE,
    "curator_blacklist": CURATOR_BLACKLIST_FILE,
    "curators_history": CURATORS_HISTORY_FILE,
    "distrokid_processed": DISTROKID_PROCESSED_FILE,
    "gmail_prompts": GMAIL_PROMPTS_FILE,
    "history": HISTORY_FILE,
    "opencode_review_proposals": OPENCODE_REVIEW_PROPOSALS_FILE,
    "opencode_review_state": OPENCODE_REVIEW_STATE_FILE,
    "pending_comment_replies": PENDING_COMMENT_REPLIES_FILE,
    "pending_emails": PENDING_EMAILS_FILE,
    "pending_unsubscribes": PENDING_UNSUBSCRIBES_FILE,
    "prompts": PROMPTS_FILE,
    "scheduler_profile": SCHEDULER_PROFILE_FILE,
    "seen_comments": SEEN_COMMENTS_FILE,
    "social_audit_prompts": SOCIAL_AUDIT_PROMPTS_FILE,
    "social_audit_proposals": SOCIAL_AUDIT_PROPOSALS_FILE,
    "subscriptions": SUBSCRIPTIONS_FILE,
    "yt_audit_history": YT_AUDIT_HISTORY_FILE,
    "yt_audit_prompts": YT_AUDIT_PROMPTS_FILE,
    "yt_audit_proposals": YT_AUDIT_PROPOSALS_FILE,
    "yt_launch_checks": YT_LAUNCH_CHECKS_FILE,
    "yt_playlist_proposals": YT_PLAYLIST_PROPOSALS_FILE,
    "yt_schedule_proposals": YT_SCHEDULE_PROPOSALS_FILE,
}
