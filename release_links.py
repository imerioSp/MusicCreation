"""Helper deterministici per collegare Drive URL, slug e link YouTube a history.json (0 token AI)."""
from __future__ import annotations

import channels
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

from core_utils import atomic_write_json, load_json_safe
from state_paths import state_path


def slugify_track_name(text: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9\s_-]", "", str(text or "").strip())
    slug = re.sub(r"[\s-]+", "_", clean).strip("_").lower()
    return slug[:64]


def _extract_primary_youtube_url(yt_links_path: str | Path) -> str:
    p = Path(yt_links_path)
    if not p.is_file():
        return ""
    text = p.read_text(encoding="utf-8", errors="ignore")
    urls = re.findall(r"https?://(?:www\.)?(?:youtube\.com|youtu\.be)/[^\s<>\"'\)\]]+", text)
    for u in urls:
        if "youtu.be/" in u or "/watch" in u:
            return u.rstrip(".,;)")
    return urls[0].rstrip(".,;)") if urls else ""


def _is_valid_drive_url(url: str) -> bool:
    u = str(url or "").strip()
    return u.startswith("https://drive.google.com/")


def attach_release_links_to_history(
    history_path: str | Path | None = None,
    *,
    idea_id: str = "",
    song_name: str = "",
    artist_name: str = "",
    drive_url: str = "",
    folder_name: str = "",
    yt_links_path: str | Path = "output/youtube_links.txt",
) -> bool:
    """Aggiorna il record corrispondente in history.json con slug, drive_url e youtube_url."""
    h_path = Path(history_path) if history_path is not None else Path(state_path("history.json"))
    raw = load_json_safe(str(h_path), [])
    history: list[Any] = raw if isinstance(raw, list) else []

    clean_slug = slugify_track_name(song_name)
    valid_drive = str(drive_url or "").strip() if _is_valid_drive_url(drive_url) else ""
    yt_url = _extract_primary_youtube_url(yt_links_path)

    if not any([clean_slug, valid_drive, yt_url]):
        return False

    target: dict[str, Any] | None = None
    iid = str(idea_id or "").strip()
    if iid:
        for item in reversed(history):
            if isinstance(item, dict) and str(item.get("id") or "").strip() == iid:
                target = item
                break

    if target is None and clean_slug:
        for item in reversed(history):
            if not isinstance(item, dict):
                continue
            item_slug = slugify_track_name(item.get("slug") or item.get("title") or "")
            if item_slug and (item_slug == clean_slug or clean_slug in item_slug or item_slug in clean_slug):
                target = item
                break

    if target is None:
        if not valid_drive and not yt_url:
            return False
        title = song_name.replace("_", " ").strip().title() if song_name else (folder_name or "Untitled Track")
        target = {
            "id": iid or f"rel_{int(time.time())}",
            "status": "approved",
            "channel": artist_name or channels.A(),
            "title": title,
        }
        history.append(target)

    changed = False
    if clean_slug and target.get("slug") != clean_slug:
        target["slug"] = clean_slug
        changed = True
    if valid_drive and target.get("drive_url") != valid_drive:
        target["drive_url"] = valid_drive
        changed = True
    if folder_name and target.get("drive_folder") != folder_name:
        target["drive_folder"] = folder_name
        changed = True
    if yt_url and target.get("youtube_url") != yt_url:
        target["youtube_url"] = yt_url
        changed = True

    if changed:
        atomic_write_json(str(h_path), history)
    return changed


def find_press_kit_for_track(
    title: str,
    artist: str = "",
    *,
    history_path: str | Path | None = None,
) -> dict[str, str] | None:
    """Cerca in history.json il link Google Drive (Press Kit) e YouTube per un brano."""
    target_slug = slugify_track_name(title)
    if not target_slug:
        return None
    h_path = Path(history_path) if history_path is not None else Path(state_path("history.json"))
    raw = load_json_safe(str(h_path), [])
    if not isinstance(raw, list):
        return None

    art_channel_b = channels.is_b(artist or "")
    fallback_match: dict[str, str] | None = None

    for item in reversed(raw):
        if not isinstance(item, dict):
            continue
        d_url = str(item.get("drive_url") or "").strip()
        if not _is_valid_drive_url(d_url):
            continue
        cand_slug = slugify_track_name(item.get("slug") or item.get("title") or "")
        if not cand_slug:
            continue
        if not (cand_slug == target_slug or target_slug in cand_slug or cand_slug in target_slug):
            continue

        info = {
            "drive_url": d_url,
            "youtube_url": str(item.get("youtube_url") or "").strip(),
            "spotify_url": str(item.get("spotify_url") or "").strip(),
            "slug": cand_slug,
        }
        item_ch = str(item.get("channel") or item.get("artist") or "").lower()
        if not artist or (channels.is_b(item_ch) == art_channel_b):
            return info
        if fallback_match is None:
            fallback_match = info

    return fallback_match


def main() -> int:
    ok = attach_release_links_to_history(
        idea_id=os.environ.get("IDEA_ID", ""),
        song_name=os.environ.get("SONG_NAME", ""),
        artist_name=os.environ.get("ARTIST_NAME", ""),
        drive_url=os.environ.get("DRIVE_URL", ""),
        folder_name=os.environ.get("FOLDER_NAME", ""),
    )
    print("✅ Link release salvati in history.json." if ok else "ℹ️ Nessun link release da aggiornare in history.json.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
