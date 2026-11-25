import base64
import html
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import notify_buffer as nb
import smart_scheduler

BUFFER_MODE = os.environ.get("BUFFER_RELAUNCH_MODE", "addToQueue").strip()


def _cleanup_old_promo_cards(promo_dir: Path, max_age_sec: int = 7 * 86400) -> None:
    if not promo_dir.is_dir():
        return
    now = __import__("time").time()
    for f in promo_dir.iterdir():
        if f.name == ".gitkeep" or not f.is_file():
            continue
        try:
            if (now - f.stat().st_mtime) > max_age_sec:
                f.unlink()
        except Exception:
            pass


def _cleanup_old_promo_cards(promo_dir: Path, max_age_sec: int = 7 * 86400) -> None:
    if not promo_dir.is_dir():
        return
    now = __import__("time").time()
    for f in promo_dir.iterdir():
        if f.name == ".gitkeep" or not f.is_file():
            continue
        try:
            if (now - f.stat().st_mtime) > max_age_sec:
                f.unlink()
        except Exception:
            pass


def upload_promo_card_to_drive(image_bytes: bytes, filename: str) -> str:
    """Carica la Promo Card su Google Drive (cartella pubblica) e restituisce l'URL diretto per Buffer."""
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", filename or "promo_card.jpg")
    if not safe_name.lower().endswith((".jpg", ".jpeg", ".png")):
        safe_name += ".jpg"

    promo_dir = Path("tmp_media/promo_cards")
    promo_dir.mkdir(parents=True, exist_ok=True)
    _cleanup_old_promo_cards(promo_dir)
    repo_file = promo_dir / safe_name
    repo_file.write_bytes(image_bytes)

    remote_dir = "gdrive:suno_viral_agent/promo_cards"
    remote_path = f"{remote_dir}/{safe_name}"
    try:
        subprocess.run(["rclone", "copyto", str(repo_file), remote_path], check=True, capture_output=True, text=True, timeout=45)
        subprocess.run(["rclone", "link", remote_path], check=False, capture_output=True, text=True, timeout=20)
        raw = subprocess.check_output(["rclone", "lsjson", remote_dir, "--files-only"], text=True, timeout=25)
        files = json.loads(raw)
        for item in files:
            if item.get("Name") == safe_name and item.get("ID"):
                return f"https://drive.google.com/uc?export=download&id={item['ID']}"
    except Exception as e:
        print(f"[!] Upload Drive promo card non riuscito ({e}), uso fallback raw GitHub.")

    repo_slug = os.environ.get("GITHUB_REPOSITORY", "imerioSp/MusicCreation").strip()
    return f"https://raw.githubusercontent.com/{repo_slug}/main/tmp_media/promo_cards/{safe_name}"

def build_relaunch_copies(release: dict) -> dict[str, str]:
    """Genera copy SEO dedicati per il lancio Spotify su Instagram e Threads."""
    title = release.get("title", "New Track").strip()
    artist = release.get("artist", "spim ai project").strip()
    spotify_url = release.get("spotify_url", "").strip()
    track_count = int(release.get("track_count") or 1)
    pack_note = f" ({track_count} tracce / pack completo)" if track_count > 1 else ""
    is_itphonk = "itphonk" in artist.lower()

    if is_itphonk:
        ig_raw = (
            f"🔥 \"{title}\"{pack_note} è finalmente OUT su Spotify!\n\n"
            f"Bassi 808 pesanti e ritmo Brazilian Funk / Italian Phonk perfetti per car edits, gym e gaming.\n"
            f"🎧 Ascoltala ora dal link in bio e manda questo post a chi ha bisogno di carica!\n\n"
            f"#italianphonk #brazilianfunk #driftphonk #itphonk #phonkmusic"
        )
        th_raw = (
            f"🔥 \"{title}\" ({artist}) è ufficialmente su Spotify!\n"
            f"Perfetta per allenamento o guida notturna — da 1 a 10 quanto spacca il drop?\n\n"
            f"🎧 {spotify_url}\n\n#italianphonk"
        )
    else:
        ig_raw = (
            f"🚀 \"{title}\"{pack_note} è ora disponibile su Spotify!\n\n"
            f"Nuova uscita {artist}: energia Dance / Eurodance super catchy pensata per restare in testa dal primo ascolto.\n"
            f"🎧 Trovi il link in bio — salvala in playlist e condividila con un amico!\n\n"
            f"#aimusic #eurodance #newmusic #spimaiproject #dancemusic"
        )
        th_raw = (
            f"🚀 \"{title}\" ({artist}) è finalmente live su Spotify!\n"
            f"L'avete già aggiunta alla vostra playlist? Ditemi che ne pensate!\n\n"
            f"🎧 {spotify_url}\n\n#aimusic"
        )

    return {
        "instagram": nb.sanitize_social_copy(ig_raw, "instagram"),
        "threads": nb.sanitize_social_copy(th_raw, "threads"),
    }


def _create_image_or_text_post(channel_id: str, service: str, text: str, image_url: str = "", due_at: str = "") -> dict:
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
        "mode": "customScheduled" if due_at else BUFFER_MODE,
        **({"dueAt": due_at} if due_at else {}),
    }
    svc = service.lower()
    if image_url:
        post_input["assets"] = {"image": {"url": image_url}}
    if svc == "instagram":
        post_input["metadata"] = {"instagram": {"type": "post", "shouldShareToFeed": True}}

    try:
        res = nb.buffer_graphql(mutation, {"input": post_input})
        out = res.get("createPost", {})
        if due_at and out.get("message"):
            post_input.pop("dueAt", None)
            post_input["mode"] = "addToQueue"
            res = nb.buffer_graphql(mutation, {"input": post_input})
            return res.get("createPost", {})
        return out
    except Exception:
        if due_at:
            post_input.pop("dueAt", None)
            post_input["mode"] = "addToQueue"
            res = nb.buffer_graphql(mutation, {"input": post_input})
            return res.get("createPost", {})
        raise


def relaunch_releases_on_buffer(releases, already_processed_urls, get_gmail_service_fn, accounts_tokens_map, send_telegram_fn=None, allowed_services=None, service_results=None):
    """Pubblica su Buffer (Instagram + Threads) la Promo Card DistroKid + link Spotify per ogni nuova uscita."""
    tok_spim = os.environ.get("BUFFER_API_TOKEN", "").strip()
    tok_itphonk = os.environ.get("BUFFER_API_ITPHONK", "").strip()
    posted_count = 0

    for rel in releases or []:
        spotify_url = rel.get("spotify_url", "").strip()
        if not spotify_url or spotify_url in already_processed_urls:
            continue

        artist = rel.get("artist", "spim ai project")
        is_itphonk = "itphonk" in artist.lower()
        active_token = tok_itphonk if is_itphonk else tok_spim
        if not active_token:
            print(f"[Buffer Relaunch] Token mancante per {artist}, salto {rel.get('title')}.")
            continue

        # Scarica la Promo Card da Gmail e la carica su Drive (se disponibile)
        image_url = ""
        promo = rel.get("promo_card")
        if promo and promo.get("message_id") and promo.get("attachment_id"):
            acc_key = str(promo.get("account") or rel.get("source_account") or "").lower()
            token = accounts_tokens_map.get(acc_key)
            if token:
                try:
                    svc = get_gmail_service_fn(token)
                    att = svc.users().messages().attachments().get(
                        userId="me",
                        messageId=promo["message_id"],
                        id=promo["attachment_id"],
                    ).execute()
                    img_bytes = base64.urlsafe_b64decode(att["data"])
                    image_url = upload_promo_card_to_drive(img_bytes, promo.get("filename", "promo_card.jpg"))
                except Exception as e:
                    print(f"[!] Errore upload Promo Card su Drive per {rel.get('title')}: {e}")

        nb.BUFFER_API_TOKEN = active_token
        try:
            channels = nb.get_buffer_channels()
        except Exception as e:
            print(f"[!] Errore lettura canali Buffer per {artist}: {e}")
            continue

        copies = build_relaunch_copies(rel)
        outcomes = []

        target_svcs = set(allowed_services) if allowed_services else {"instagram", "threads"}
        for ch in channels:
            svc = str(ch.get("service", "")).lower()
            if svc not in target_svcs:
                continue
            if svc == "instagram" and not image_url:
                outcomes.append("⚠️ instagram (no Promo Card)")
                continue

            booked_ch = nb.get_buffer_scheduled_datetimes(ch.get("organizationId", ""), ch["id"])
            due_utc, due_lbl = smart_scheduler.compute_best_schedule(
                svc, artist=artist, market="Italian", min_lead_hours=1.0, booked_datetimes_utc=booked_ch
            )
            res = _create_image_or_text_post(ch["id"], svc, copies[svc], image_url=image_url, due_at=due_utc)
            if res.get("message"):
                outcomes.append(f"❌ {svc}")
                print(f"[!] Buffer Relaunch ({svc}): {res['message']}")
            else:
                outcomes.append(f"✅ {svc} ({due_lbl})")
                posted_count += 1
                if isinstance(service_results, dict):
                    service_results.setdefault(spotify_url, {})[svc] = True

        if outcomes and send_telegram_fn:
            send_telegram_fn(
                f"📣 <b>Rilancio Spotify su Buffer ({html.escape(str(artist))})</b>\n"
                f"🎵 <b>Brano:</b> {html.escape(str(rel.get('title', '')))}\n"
                f"📡 {' | '.join(outcomes)}"
            )

    return posted_count
