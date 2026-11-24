import time
import json
import os
import re
import subprocess
from pathlib import Path
import requests

WEBHOOK_URL = os.environ.get("GROK_WEBHOOK_URL", "").strip()
KEY = os.environ.get("GROK_WEBHOOK_KEY", "").strip()
FOLDER_NAME = os.environ.get("FOLDER_NAME", "").strip()
ARTIST = os.environ.get("ARTIST_NAME", "spim ai project").strip()
SONG_NAME = os.environ.get("SONG_NAME", "").strip()

if not WEBHOOK_URL:
    print("⚠️ GROK_WEBHOOK_URL non configurato, salto invocazione Grok Bot.")
    raise SystemExit(0)


def drive_file_url(file_id: str) -> str:
    return f"https://drive.google.com/file/d/{file_id}/view"


def get_drive_files(folder_name: str) -> list[dict]:
    if not folder_name:
        return []
    cmd = ["rclone", "lsjson", f"gdrive:suno_viral_agent/{folder_name}", "--files-only"]
    raw = subprocess.check_output(cmd, text=True)
    return json.loads(raw)


def find_file_url(files: list[dict], keywords: tuple[str, ...], exts: tuple[str, ...]) -> str:
    # 1. Cerca corrispondenza esatta per parola chiave + estensione
    for kw in keywords:
        for f in files:
            name = f["Name"].lower()
            if name.endswith(exts) and kw in name:
                return drive_file_url(f["ID"])
    # 2. Fallback: primo file con quell'estensione
    for f in files:
        if f["Name"].lower().endswith(exts):
            return drive_file_url(f["ID"])
    return ""


def get_youtube_url() -> str:
    yt_file = Path("output/youtube_links.txt")
    if not yt_file.is_file():
        return ""
    text = yt_file.read_text(encoding="utf-8")
    urls = re.findall(r"https?://(?:www\.)?(?:youtube\.com|youtu\.be)/\S+", text)
    return urls[0] if urls else ""


files = get_drive_files(FOLDER_NAME)
video_exts = (".mp4", ".mov")
audio_exts = (".wav", ".mp3", ".m4a", ".flac")

tiktok_drive = find_file_url(files, ("tiktok", "9x16", "vertical", "short", "reel"), video_exts)
instagram_drive = find_file_url(files, ("instagram", "reel", "ig", "9x16", "vertical", "tiktok"), video_exts)
audio_drive = find_file_url(files, ("master", "final", "audio", "track", "song"), audio_exts)

title = SONG_NAME.replace("_", " ").strip().title() if SONG_NAME else FOLDER_NAME
channel = "itphonk" if "itphonk" in ARTIST.lower() else "spimaiproject"

payload = {
    "youtube_url": get_youtube_url(),
    "tiktok_drive": tiktok_drive,
    "instagram_drive": instagram_drive,
    "audio_drive": audio_drive,
    "title": title,
    "artist": ARTIST,
    "channel": channel,
}

print("Payload inviato a Grok Bot:", json.dumps(payload, indent=2, ensure_ascii=False))

headers = {"Content-Type": "application/json"}
if KEY:
    headers["Authorization"] = f"Bearer {KEY}"

last_err = None
for attempt in range(3):
    try:
        resp = requests.post(WEBHOOK_URL, json=payload, headers=headers, timeout=20)
        print(f"Grok Bot webhook status: {resp.status_code}")
        print(resp.text[:300])
        resp.raise_for_status()
        last_err = None
        break
    except Exception as e:
        last_err = e
        if attempt < 2:
            time.sleep(3 * (attempt + 1))
if last_err:
    raise last_err
