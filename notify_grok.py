"""Notifiche e integrazione con Grok."""

import channels
import json
import os
import re
import subprocess
from pathlib import Path
import requests


def drive_file_url(file_id: str) -> str:
    return f"https://drive.google.com/file/d/{file_id}/view"




def drive_roots() -> list[str]:
    """Cartelle Drive radice da DRIVE_SOCIAL_ROOTS, default generico MusicCreation."""
    raw = os.environ.get("DRIVE_SOCIAL_ROOTS", "")
    roots = [part.strip() for part in raw.split(",") if part.strip()]
    return roots or ["MusicCreation"]


def drive_root() -> str:
    return drive_roots()[0]

def get_drive_files(folder_name: str) -> list[dict]:
    if not folder_name:
        return []
    cmd = ["rclone", "lsjson", f"gdrive:{drive_root()}/{folder_name}", "--files-only"]
    raw = subprocess.check_output(cmd, text=True, timeout=30)
    return json.loads(raw)


def find_file_url(files: list[dict], keywords: tuple[str, ...], exts: tuple[str, ...]) -> str:
    for kw in keywords:
        for f in files:
            name = str(f.get("Name") or "").lower()
            if name.endswith(exts) and kw in name and f.get("ID"):
                return drive_file_url(f["ID"])
    for f in files:
        name = str(f.get("Name") or "").lower()
        if name.endswith(exts) and f.get("ID"):
            return drive_file_url(f["ID"])
    return ""


def get_youtube_url(yt_links_path: str = "output/youtube_links.txt") -> str:
    yt_file = Path(yt_links_path)
    if not yt_file.is_file():
        return ""
    text = yt_file.read_text(encoding="utf-8")
    urls = re.findall(r"https?://(?:www\.)?(?:youtube\.com|youtu\.be)/\S+", text)
    for u in urls:
        if "youtu.be/" in u or "/watch" in u:
            return u
    return urls[0] if urls else ""


def build_payload(
    files: list[dict],
    folder_name: str = "",
    drive_url: str = "",
    artist: str = channels.A(),
    song_name: str = "",
    youtube_url: str = "",
) -> dict:
    video_exts = (".mp4", ".mov")
    audio_exts = (".wav", ".mp3", ".m4a", ".flac")
    image_exts = (".jpg", ".jpeg", ".png", ".webp")

    tiktok_drive = find_file_url(files, ("_tiktok_9x16", "9x16", "vertical", "reel"), video_exts)
    instagram_drive = find_file_url(files, ("instagram", "_short_18s_9x16", "_tiktok_9x16", "9x16", "vertical"), video_exts)
    audio_drive = find_file_url(files, ("_studio_24bit", "master", "final", "lyria"), audio_exts)
    cover_drive = find_file_url(files, ("cover", "thumb_16x9", "thumb_9x16", "artwork"), image_exts)

    title = song_name.replace("_", " ").strip().title() if song_name else folder_name
    channel = "channel_b" if channels.is_b(artist) else channels.A()

    return {
        "youtube_url": youtube_url,
        "tiktok_drive": tiktok_drive,
        "instagram_drive": instagram_drive,
        "audio_drive": audio_drive,
        "cover_drive": cover_drive,
        "drive_url": drive_url,
        "folder_name": folder_name,
        "title": title,
        "artist": artist,
        "channel": channel,
    }


def main() -> bool:
    webhook_url = os.environ.get("GROK_WEBHOOK_URL", "").strip()
    if not webhook_url:
        print("⚠️ GROK_WEBHOOK_URL non configurato, salto invocazione Grok Bot.")
        return False

    key = (os.environ.get("GROK_WEBHOOK_KEY") or os.environ.get("GROK_WEBHOOK_TOKEN") or "").strip()
    folder_name = os.environ.get("FOLDER_NAME", "").strip()
    drive_url = os.environ.get("DRIVE_URL", "").strip()
    artist = os.environ.get("ARTIST_NAME", channels.A()).strip() or channels.A()
    song_name = os.environ.get("SONG_NAME", "").strip()

    files = get_drive_files(folder_name)
    payload = build_payload(
        files=files,
        folder_name=folder_name,
        drive_url=drive_url,
        artist=artist,
        song_name=song_name,
        youtube_url=get_youtube_url(),
    )
    print("Payload inviato a Grok Bot:", json.dumps(payload, indent=2, ensure_ascii=False))

    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"

    resp = requests.post(webhook_url, json=payload, headers=headers, timeout=20)
    print(f"Grok Bot webhook status: {resp.status_code}")
    print(resp.text[:300])
    resp.raise_for_status()
    return True


if __name__ == "__main__":
    main()
