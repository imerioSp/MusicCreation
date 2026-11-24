import json
import os
import re
import subprocess
import time
from pathlib import Path
import requests

BUFFER_API_URL = "https://api.buffer.com"
BUFFER_API_TOKEN = os.environ.get("BUFFER_API_TOKEN", "").strip()
BUFFER_MODE = os.environ.get("BUFFER_MODE", "addToQueue").strip()  # addToQueue | saveAsDraft
FOLDER_NAME = os.environ.get("FOLDER_NAME", "").strip()
ARTIST = os.environ.get("ARTIST_NAME", "spim ai project").strip()
SONG_NAME = os.environ.get("SONG_NAME", "").strip()


def buffer_graphql(query: str, variables: dict | None = None, retries: int = 3) -> dict:
    headers = {
        "Authorization": f"Bearer {BUFFER_API_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {"query": query}
    if variables:
        payload["variables"] = variables

    last_err = None
    for attempt in range(retries):
        try:
            r = requests.post(BUFFER_API_URL, json=payload, headers=headers, timeout=25)
            r.raise_for_status()
            data = r.json()
            if data.get("errors"):
                raise RuntimeError(f"Buffer GraphQL errors: {data['errors']}")
            return data.get("data", {})
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"Chiamata Buffer fallita dopo {retries} tentativi: {last_err}") from last_err


def get_buffer_channels() -> list[dict]:
    org_data = buffer_graphql("query { account { organizations { id name } } }")
    orgs = org_data.get("account", {}).get("organizations", [])
    if not orgs:
        return []

    org_id = orgs[0]["id"]
    ch_query = """
    query GetChannels($input: ChannelsInput!) {
      channels(input: $input) {
        id
        name
        service
      }
    }
    """
    ch_data = buffer_graphql(ch_query, {"input": {"organizationId": org_id}})
    return ch_data.get("channels", [])


def get_drive_files(folder_name: str) -> list[dict]:
    if not folder_name:
        return []
    cmd = ["rclone", "lsjson", f"gdrive:suno_viral_agent/{folder_name}", "--files-only"]
    raw = subprocess.check_output(cmd, text=True)
    return json.loads(raw)


def drive_direct_url(folder_name: str, file_obj: dict) -> str:
    """Abilita la condivisione link via rclone (se necessario) e restituisce l'URL diretto per Buffer."""
    try:
        subprocess.run(
            ["rclone", "link", f"gdrive:suno_viral_agent/{folder_name}/{file_obj['Name']}"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except Exception:
        pass
    return f"https://drive.google.com/uc?export=download&id={file_obj['ID']}"


def find_drive_file(files: list[dict], keywords: tuple[str, ...], exts: tuple[str, ...]) -> dict | None:
    for kw in keywords:
        for f in files:
            name = f["Name"].lower()
            if name.endswith(exts) and kw in name:
                return f
    for f in files:
        if f["Name"].lower().endswith(exts):
            return f
    return None


def get_youtube_url() -> str:
    yt_file = Path("output/youtube_links.txt")
    if not yt_file.is_file():
        return ""
    text = yt_file.read_text(encoding="utf-8")
    urls = re.findall(r"https?://(?:www\.)?(?:youtube\.com|youtu\.be)/\S+", text)
    return urls[0] if urls else ""


def get_social_caption(fallback_title: str) -> str:
    for p in sorted(Path("output").glob("*_social_pack.txt")):
        raw = p.read_text(encoding="utf-8")
        m = re.search(r"=== TIKTOK / REELS CAPTION ===\s*(.+)", raw, re.DOTALL)
        if m:
            return m.group(1).strip()[:1800]
    return f"{fallback_title} — {ARTIST} 🔥 #aimusic #viral"


def create_buffer_post(channel_id: str, service: str, text: str, video_url: str = "", image_url: str = "") -> dict:
    mutation = """
    mutation CreatePost($input: CreatePostInput!) {
      createPost(input: $input) {
        ... on PostActionSuccess {
          post {
            id
            status
          }
        }
        ... on MutationError {
          message
        }
      }
    }
    """
    post_input: dict = {
        "channelId": channel_id,
        "text": text,
        "schedulingType": "automatic",
        "mode": BUFFER_MODE,
    }

    svc = service.lower()
    if svc in ("instagram", "tiktok") and video_url:
        post_input["assets"] = {"videos": [{"url": video_url}]}
        if svc == "instagram":
            post_input["metadata"] = {"instagram": {"type": "reel", "shouldShareToFeed": True}}
    elif svc == "threads" and image_url:
        post_input["assets"] = {"images": [{"url": image_url}]}

    res = buffer_graphql(mutation, {"input": post_input})
    return res.get("createPost", {})


def main():
    if not BUFFER_API_TOKEN:
        print("⚠️ BUFFER_API_TOKEN non configurato, salto pubblicazione su Buffer.")
        return

    if "itphonk" in ARTIST.lower():
        print("ℹ️ Canale ItPhonk: salto invio a Buffer (collegato solo a spim ai project).")
        return

    channels = get_buffer_channels()
    target_services = {"instagram", "threads", "tiktok"}
    selected = [c for c in channels if str(c.get("service", "")).lower() in target_services]
    if not selected:
        print("⚠️ Nessun canale Instagram/Threads/TikTok trovato su Buffer.")
        return

    files = get_drive_files(FOLDER_NAME)
    short_file = find_drive_file(files, ("short_18s", "tiktok", "9x16"), (".mp4", ".mov"))
    cover_file = find_drive_file(files, ("cover", "thumb_9x16"), (".jpg", ".jpeg", ".png"))

    video_url = drive_direct_url(FOLDER_NAME, short_file) if short_file else ""
    image_url = drive_direct_url(FOLDER_NAME, cover_file) if cover_file else ""
    yt_url = get_youtube_url()

    title = SONG_NAME.replace("_", " ").strip().title() if SONG_NAME else FOLDER_NAME
    base_caption = get_social_caption(title)
    threads_text = f"{base_caption}\n\n▶️ {yt_url}".strip() if yt_url else base_caption

    for ch in selected:
        svc = str(ch.get("service", "")).lower()
        ch_id = ch["id"]
        ch_name = ch.get("name", svc)

        if svc in ("instagram", "tiktok") and not video_url:
            print(f"⚠️ Nessun video verticale trovato su Drive per {svc}, salto.")
            continue

        text = threads_text[:490] if svc == "threads" else base_caption
        result = create_buffer_post(ch_id, svc, text, video_url=video_url, image_url=image_url)
        if result.get("message"):
            print(f"❌ Buffer ({svc} - {ch_name}): {result['message']}")
        else:
            post_id = result.get("post", {}).get("id", "ok")
            print(f"✅ Buffer ({svc} - {ch_name}): post accodato ({post_id})")


if __name__ == "__main__":
    main()
