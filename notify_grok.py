import os
from pathlib import Path
import requests

WEBHOOK_URL = os.environ.get("GROK_WEBHOOK_URL", "").strip()
WEBHOOK_TOKEN = os.environ.get("GROK_WEBHOOK_TOKEN", "").strip()

if not WEBHOOK_URL:
    print("⚠️ GROK_WEBHOOK_URL non configurato, salto invocazione Grok Bot.")
    raise SystemExit(0)

output_dir = Path("output")
yt_file = output_dir / "youtube_links.txt"
yt_links = (
    [line.strip() for line in yt_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    if yt_file.is_file()
    else []
)

# Elenca i file video e copertine caricati nella cartella Drive
media_files = (
    sorted(p.name for p in output_dir.iterdir() if p.suffix.lower() in {".mp4", ".mov", ".jpg", ".png"})
    if output_dir.is_dir()
    else []
)

payload = {
    "event": "schedule_social",
    "artist_name": os.environ.get("ARTIST_NAME", "spim ai project"),
    "song_name": os.environ.get("SONG_NAME", ""),
    "genre": os.environ.get("USER_GENRE_INPUT", ""),
    "market": os.environ.get("MARKET", "Italy"),
    "folder_name": os.environ.get("FOLDER_NAME", ""),
    "drive_url": os.environ.get("DRIVE_URL", ""),
    "youtube_links": yt_links,
    "media_files": media_files,
}

headers = {"Content-Type": "application/json"}
if WEBHOOK_TOKEN:
    headers["Authorization"] = f"Bearer {WEBHOOK_TOKEN}"

resp = requests.post(WEBHOOK_URL, json=payload, headers=headers, timeout=20)
print(f"Grok Bot webhook status: {resp.status_code}")
print(resp.text[:300])
resp.raise_for_status()
