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

OWNER = "imerioSp"
REPO = "MusicCreation"
HISTORY_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/history.json"
DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/run_agent.yml/dispatches"
SMART_RELEASE_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/smart_release_launch.yml/dispatches"
COMMENTS_MONITOR_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/comments_monitor_cron.yml/dispatches"
TRANSLATE_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/translate_song_autonomous.yml/dispatches"
YT_PROPOSALS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/yt_audit_proposals.json"
SOCIAL_PROPOSALS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/social_audit_proposals.json"
SOCIAL_APPLY_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/apply_social_audit.yml/dispatches"
YT_PLAYLIST_PROPOSALS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/yt_playlist_proposals.json"
YT_PLAYLIST_APPLY_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/apply_yt_playlist.yml/dispatches"
YT_SCHEDULE_PROPOSALS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/yt_schedule_proposals.json"
YT_SCHEDULE_APPLY_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/apply_yt_schedule.yml/dispatches"
YT_APPLY_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/apply_yt_audit.yml/dispatches"
YT_AUDIT_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/yt_catalog_audit.yml/dispatches"
IDEAS_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/ideas_cron.yml/dispatches"
WEEKLY_PULSE_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/weekly_pulse.yml/dispatches"
YT_HISTORY_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/yt_audit_history.json"
YT_PROMPTS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/yt_audit_prompts.json"
PENDING_MAILS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/pending_emails.json"
PENDING_REPLIES_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/pending_comment_replies.json"
SEND_REPLY_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/send_comment_reply.yml/dispatches"
SEND_MAIL_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/send_curator_email.yml/dispatches"
PENDING_UNSUBS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/pending_unsubscribes.json"
UNSUB_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/unsubscribe_service.yml/dispatches"
SUBSCRIPTIONS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/subscriptions.json"
CURATORS_HISTORY_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/curators_history.json"
DIGEST_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/gmail_digest_cron.yml/dispatches"
MARK_READ_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/mark_gmail_read.yml/dispatches"
WORKFLOW_RUNS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/runs?per_page=8"
