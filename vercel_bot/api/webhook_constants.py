"""Costanti condivise del webhook Vercel."""

import os

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
ALLOWED_USER_ID = os.environ.get("ALLOWED_USER_ID", "").strip()
TELEGRAM_WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
GROK_TRANSLATION_WEBHOOK_URL = (
    os.environ.get("GROK_TRANSLATION_WEBHOOK_URL", "").strip()
    or os.environ.get("GROK_WEBHOOK_URL", "").strip()
)
GROK_WEBHOOK_KEY = os.environ.get("GROK_WEBHOOK_KEY", "").strip()

def _repo_identity(*names: str) -> tuple[str, str]:
    """(owner, repo) da una variabile ``owner/nome``; ("", "") se assente o non valida."""
    for name in names:
        owner, sep, repo = os.environ.get(name, "").strip().partition("/")
        if sep and owner and repo and "/" not in repo:
            return owner, repo
    return "", ""


# Nessun default: il repository è quello di chi esegue il deploy (fail-closed).
OWNER, REPO = _repo_identity("BOT_REPO", "GITHUB_REPOSITORY")
if not OWNER:
    OWNER = os.environ.get("VERCEL_GIT_REPO_OWNER", "").strip()
    REPO = os.environ.get("VERCEL_GIT_REPO_SLUG", "").strip()
if not (OWNER and REPO):
    OWNER, REPO = "", ""

# File con dati di terzi o finanziari: esistono solo in STATE_REPO (privato).
PRIVATE_STATE_FILES = frozenset({
    "curators_history.json",
    "pending_comment_replies.json",
    "pending_emails.json",
    "pending_unsubscribes.json",
    "subscriptions.json",
})


def state_repo_for(path: str, owner: str | None = None, repo: str | None = None) -> tuple[str, str]:
    """Repository che ospita il file di stato ``path``.

    Con ``STATE_REPO`` tutto lo stato vive lì; senza, i file privati non hanno
    un repository (la scrittura fallisce) e gli altri restano nel codice.
    """
    state_owner, state_repo = _repo_identity("STATE_REPO")
    if state_owner:
        return state_owner, state_repo
    if path.rsplit("/", 1)[-1] in PRIVATE_STATE_FILES:
        return "", ""
    return (OWNER if owner is None else owner), (REPO if repo is None else repo)


def contents_url(path: str, owner: str | None = None, repo: str | None = None) -> str:
    state_owner, state_name = state_repo_for(path, owner, repo)
    return f"https://api.github.com/repos/{state_owner}/{state_name}/contents/{path}"


HISTORY_URL = contents_url("history.json")
DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/run_agent.yml/dispatches"
SMART_RELEASE_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/smart_release_launch.yml/dispatches"
COMMENTS_MONITOR_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/comments_monitor_cron.yml/dispatches"
TRANSLATE_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/translate_song_autonomous.yml/dispatches"
YT_PROPOSALS_URL = contents_url("yt_audit_proposals.json")
SOCIAL_PROPOSALS_URL = contents_url("social_audit_proposals.json")
SOCIAL_APPLY_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/apply_social_audit.yml/dispatches"
YT_PLAYLIST_PROPOSALS_URL = contents_url("yt_playlist_proposals.json")
YT_PLAYLIST_APPLY_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/apply_yt_playlist.yml/dispatches"
YT_SCHEDULE_PROPOSALS_URL = contents_url("yt_schedule_proposals.json")
YT_SCHEDULE_APPLY_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/apply_yt_schedule.yml/dispatches"
YT_APPLY_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/apply_yt_audit.yml/dispatches"
YT_AUDIT_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/yt_catalog_audit.yml/dispatches"
IDEAS_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/ideas_cron.yml/dispatches"
WEEKLY_PULSE_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/weekly_pulse.yml/dispatches"
YT_HISTORY_URL = contents_url("yt_audit_history.json")
YT_PROMPTS_URL = contents_url("yt_audit_prompts.json")
PENDING_MAILS_URL = contents_url("pending_emails.json")
PENDING_REPLIES_URL = contents_url("pending_comment_replies.json")
SEND_REPLY_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/send_comment_reply.yml/dispatches"
SEND_MAIL_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/send_curator_email.yml/dispatches"
PENDING_UNSUBS_URL = contents_url("pending_unsubscribes.json")
UNSUB_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/unsubscribe_service.yml/dispatches"
SUBSCRIPTIONS_URL = contents_url("subscriptions.json")
CURATORS_HISTORY_URL = contents_url("curators_history.json")
DIGEST_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/gmail_digest_cron.yml/dispatches"
MARK_READ_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/mark_gmail_read.yml/dispatches"
WORKFLOW_RUNS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/runs?per_page=8"
