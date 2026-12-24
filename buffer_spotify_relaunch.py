"""Rilancio su Buffer dei contenuti collegati a Spotify."""

import channels
import base64
import html
import json
import os
from pathlib import Path
import re
import subprocess
import time
import notify_buffer as nb
import smart_scheduler

BUFFER_MODE = os.environ.get("BUFFER_RELAUNCH_MODE", "addToQueue").strip()


def _cleanup_old_promo_cards(promo_dir: Path, max_age_sec: int = 7 * 86400) -> None:
    if not promo_dir.is_dir():
        return
    now = time.time()
    for f in promo_dir.iterdir():
        if f.name == ".gitkeep" or not f.is_file():
            continue
        try:
            if (now - f.stat().st_mtime) > max_age_sec:
                f.unlink()
        except Exception as exc:
            print(f"[warn][buffer_spotify_relaunch] cleanup promo card: {type(exc).__name__}: {str(exc)[:120]}")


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
        raw = subprocess.check_output(["rclone", "lsjson", remote_dir, "--files-only", "--include", safe_name], text=True, timeout=25)
        files = json.loads(raw)
        for item in files:
            if item.get("Name") == safe_name and item.get("ID"):
                try:
                    repo_file.unlink(missing_ok=True)
                except Exception as exc:
                    print(f"[warn][buffer_spotify_relaunch] rimozione file locale promo card: {type(exc).__name__}: {str(exc)[:120]}")
                return f"https://drive.google.com/uc?export=download&id={item['ID']}"
    except Exception as e:
        print(f"[!] Upload Drive promo card non riuscito ({e}), uso fallback raw GitHub.")

    repo_slug = str(os.environ.get("GITHUB_REPOSITORY") or "").strip()
    if not repo_slug:
        raise RuntimeError("GITHUB_REPOSITORY non configurato: impossibile costruire l'URL pubblico della promo card.")
    return f"https://raw.githubusercontent.com/{repo_slug}/main/tmp_media/promo_cards/{safe_name}"

def build_relaunch_copies(release: dict, *, smart_link_base: str | None = None) -> dict[str, str]:
    """
    Genera copy realmente nativi per piattaforma (mai copia-incolla):
    - TikTok: 1-2 righe secche, hook gym/meme, max 3-4 hashtag di nicchia, ZERO link.
    - Instagram Reels: hook + CTA salvataggio + rimando a /go/<canale> in bio.
    - Threads: tono conversazionale/BTS, max 1 hashtag, link /go/<slug>?utm_source=threads.
    """
    title = release.get("title", "New Track").strip()
    artist = release.get("artist", channels.A()).strip()
    raw_spotify_url = release.get("spotify_url", "").strip()
    base_smart = (
        smart_link_base if smart_link_base is not None else os.environ.get("SMART_LINK_BASE_URL", "")
    ).strip().rstrip("/")
    slug = re.sub(r"[\s-]+", "_", re.sub(r"[^a-zA-Z0-9\s_-]", "", title)).strip("_").lower()[:64]
    threads_url = f"{base_smart}/go/{slug}?utm_source=threads" if (base_smart and slug) else raw_spotify_url
    track_count = int(release.get("track_count") or 1)
    pack_note = f" ({track_count} tracce)" if track_count > 1 else ""
    is_channel_b = channels.is_b(artist)

    if is_channel_b:
        bio_path = f"/go/{channels.slug(channels.SECONDARY)}"
        tt_raw = (
            f"POV: parte il drop di \"{title}\" all'ultima serie in palestra 💀🔥\n"
            f"Normale o Slowed + Reverb? Scrivilo sotto 👇\n\n"
            f"#brazilianphonk {channels.hashtag(channels.SECONDARY)} #gymmusic #italianphonk"
        )
        ig_raw = (
            f"🔥 \"{title}\"{pack_note} è OUT ora!\n"
            f"Bassi 808 spinti e drop Brazilian Funk pensati per car edit, gym e gaming.\n"
            f"💾 Salva questo audio per il prossimo workout e ascolta il brano completo dal link in bio ({bio_path})!\n\n"
            f"#brazilianphonk {channels.hashtag(channels.SECONDARY)} #italianphonk #gymmusic"
        )
        th_raw = (
            f"Dietro le quinte di \"{title}\" ({artist}): abbiamo spinto gli 808 finché non tremava la scrivania 😅\n"
            f"Da 1 a 10 quanto spacca il drop?\n\n"
            f"🎧 {threads_url}\n\n#italianphonk"
        )
    else:
        bio_path = f"/go/{channels.slug(channels.PRIMARY)}"
        tt_raw = (
            f"Quando \"{title}\" ti entra in testa e non esce più 😂🚀\n"
            f"Quale altra lingua o meme dovremmo fare? 👇\n\n"
            f"#aimusic #eurodance #mememusic {channels.hashtag(channels.PRIMARY)}"
        )
        ig_raw = (
            f"🚀 \"{title}\"{pack_note} è finalmente disponibile!\n"
            f"Energia Dance / Eurodance super catchy pensata per restare in testa al primo ascolto.\n"
            f"💾 Salva questo audio per i tuoi Reel e ascolta il brano completo dal link in bio ({bio_path})!\n\n"
            f"#aimusic #eurodance {channels.hashtag(channels.PRIMARY)} #dancemusic"
        )
        th_raw = (
            f"Dietro le quinte di \"{title}\" ({artist}): nata quasi per gioco ed è diventata la più catchy della settimana 🎶\n"
            f"Che voto le date da 1 a 10?\n\n"
            f"🎧 {threads_url}\n\n#aimusic"
        )

    return {
        "tiktok": nb.sanitize_social_copy(tt_raw, "tiktok"),
        "instagram": nb.sanitize_social_copy(ig_raw, "instagram"),
        "threads": nb.sanitize_social_copy(th_raw, "threads"),
    }


def build_content_waterfall_copies(
    title: str,
    artist: str = channels.A(),
    genre: str = "Phonk",
    *,
    smart_link_base: str | None = None,
) -> list[dict]:
    """
    Genera il piano Content Waterfall (3 uscite da 1 brano):
    - Giorno 0: Drop principale (hook più forte).
    - Giorno +3: Variante Slowed + Reverb (Phonk/Funk) o Sped Up (Dance/Pop).
    - Giorno +7: Clip breve dietro le quinte / lyric hook / risposta fan.
    """
    is_channel_b = channels.is_b(artist or "")
    is_phonk_style = is_channel_b or any(k in str(genre or "").lower() for k in ("phonk", "funk", "drift", "dark"))
    variant_label = "Slowed + Reverb" if is_phonk_style else "Sped Up"
    bio_path = f"/go/{channels.slug(channels.SECONDARY if is_channel_b else channels.PRIMARY)}"
    slug = re.sub(r"[\s-]+", "_", re.sub(r"[^a-zA-Z0-9\s_-]", "", str(title or ""))).strip("_").lower()[:64]
    base = str(smart_link_base or os.environ.get("SMART_LINK_BASE_URL") or "").strip().rstrip("/")
    th_link = f"{base}/go/{slug}?utm_source=threads" if (base and slug) else ""
    tags_tt = (
        f"#brazilianphonk {channels.hashtag(channels.SECONDARY)} #gymmusic"
        if is_channel_b
        else f"#aimusic #eurodance #mememusic {channels.hashtag(channels.PRIMARY)}"
    )
    tag_th = "#italianphonk" if is_channel_b else "#aimusic"

    day0 = build_relaunch_copies(
        {"title": title, "artist": artist, "spotify_url": th_link},
        smart_link_base=base,
    )
    day3 = {
        "tiktok": nb.sanitize_social_copy(
            f"\"{title}\" ({variant_label}) — questa versione cambia tutto 🔥\nMeglio originale o {variant_label}? 👇\n\n{tags_tt}",
            "tiktok",
        ),
        "instagram": nb.sanitize_social_copy(
            f"⚡ \"{title}\" — {variant_label} Edit!\n💾 Salva questo audio per il prossimo workout/Reel • versione completa in bio ({bio_path}).\n\n{tags_tt}",
            "instagram",
        ),
        "threads": nb.sanitize_social_copy(
            f"Abbiamo testato \"{title}\" in versione {variant_label}: quale preferite? 🎧 {th_link}\n\n{tag_th}",
            "threads",
        ),
    }
    day7 = {
        "tiktok": nb.sanitize_social_copy(
            f"Il verso di \"{title}\" che ci avete chiesto di più 🎤🔥\nQuale brano o lingua facciamo nel prossimo drop? 👇\n\n{tags_tt}",
            "tiktok",
        ),
        "instagram": nb.sanitize_social_copy(
            f"🎬 Dietro le quinte / Lyric Hook di \"{title}\" ({artist}).\n💾 Salva il Reel e scrivi nei commenti la tua prossima richiesta • link in bio ({bio_path}).\n\n{tags_tt}",
            "instagram",
        ),
        "threads": nb.sanitize_social_copy(
            f"Una settimana da \"{title}\"! Grazie per i commenti — prossima traccia: più spinta o più melodica? 🎧 {th_link}\n\n{tag_th}",
            "threads",
        ),
    }

    return [
        {"day_offset": 0, "stage": "main_drop", "label": "Giorno 0 — Drop Principale", "copies": day0},
        {"day_offset": 3, "stage": "audio_variant", "label": f"Giorno +3 — Variante {variant_label}", "copies": day3},
        {"day_offset": 7, "stage": "bts_lyric_fan", "label": "Giorno +7 — BTS / Lyric Hook / Fan Reply", "copies": day7},
    ]


def find_release_video_url_on_drive(title: str) -> str:
    """Cerca un video verticale .mp4 del brano nelle cartelle Drive (suno_viral_agent / Suno_Viral_Agent)."""
    if os.environ.get("TESTING") == "1":
        return ""
    slug = re.sub(r"[^a-z0-9]+", "", str(title or "").lower())
    if len(slug) < 3:
        return ""
    roots = [r.strip() for r in os.environ.get("DRIVE_SOCIAL_ROOTS", "suno_viral_agent,Suno_Viral_Agent").split(",") if r.strip()]
    for root in roots:
        try:
            raw_dirs = subprocess.check_output(["rclone", "lsjson", f"gdrive:{root}", "--dirs-only"], text=True, timeout=20)
            dirs = json.loads(raw_dirs)
        except Exception:
            continue
        for d in dirs:
            dname = str(d.get("Name") or "")
            if slug not in re.sub(r"[^a-z0-9]+", "", dname.lower()):
                continue
            try:
                raw_files = subprocess.check_output(["rclone", "lsjson", f"gdrive:{root}/{dname}", "--files-only"], text=True, timeout=20)
                files = json.loads(raw_files)
            except Exception:
                continue
            vid = nb.find_drive_file(files, ("short_18s", "tiktok", "9x16"), (".mp4", ".mov"))
            if vid and vid.get("ID"):
                try:
                    subprocess.run(["rclone", "link", f"gdrive:{root}/{dname}/{vid['Name']}"], check=False, capture_output=True, text=True, timeout=15)
                except Exception:
                    pass
                return f"https://drive.google.com/uc?export=download&id={vid['ID']}"
    return ""


def _create_reel_video_post(channel_id: str, service: str, text: str, video_url: str, due_at: str = "", audio_id: str = "") -> dict:
    mutation = """
    mutation CreatePost($input: CreatePostInput!) {
      createPost(input: $input) {
        ... on PostActionSuccess { post { id status } }
        ... on MutationError { message }
      }
    }
    """
    svc = service.lower()
    payload: dict = {
        "channelId": channel_id,
        "text": text,
        "schedulingType": "automatic",
        "mode": "customScheduled" if due_at else BUFFER_MODE,
        "assets": [{"video": {"url": video_url}}],
        **({"dueAt": due_at} if due_at else {}),
    }
    if svc == "instagram":
        ig_meta: dict = {"type": "reel", "shouldShareToFeed": True}
        if audio_id:
            ig_meta["audio"] = {"audioId": audio_id}
        payload["metadata"] = {"instagram": ig_meta}

    try:
        res = nb.buffer_graphql(mutation, {"input": payload})
        out = res.get("createPost", {})
        if audio_id and out.get("message") and svc == "instagram":
            payload["metadata"] = {"instagram": {"type": "reel", "shouldShareToFeed": True}}
            out = nb.buffer_graphql(mutation, {"input": payload}).get("createPost", {})
        return out
    except Exception:
        if audio_id and svc == "instagram":
            payload["metadata"] = {"instagram": {"type": "reel", "shouldShareToFeed": True}}
            return nb.buffer_graphql(mutation, {"input": payload}).get("createPost", {})
        raise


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
    svc = service.lower()
    base_input: dict = {
        "channelId": channel_id,
        "text": text,
        "schedulingType": "automatic",
        "mode": "customScheduled" if due_at else BUFFER_MODE,
        **({"dueAt": due_at} if due_at else {}),
    }
    if image_url:
        base_input["assets"] = [{"image": {"url": image_url}}]
    if svc == "instagram":
        base_input["metadata"] = {"instagram": {"type": "post", "shouldShareToFeed": True}}

    def _attempt(payload: dict) -> dict:
        res = nb.buffer_graphql(mutation, {"input": payload})
        return res.get("createPost", {})

    attempts = [dict(base_input)]
    if svc == "instagram" and "metadata" in base_input:
        attempts.append({**base_input, "metadata": {"instagram": {"type": "post"}}})
        attempts.append({k: v for k, v in base_input.items() if k != "metadata"})

    last_err = None
    for cand in attempts:
        try:
            out = _attempt(cand)
            if due_at and out.get("message"):
                q_cand = {k: v for k, v in cand.items() if k != "dueAt"}
                q_cand["mode"] = "addToQueue"
                out = _attempt(q_cand)
            if not out.get("message"):
                return out
            last_err = out["message"]
        except Exception as exc:
            last_err = exc
            err_low = str(exc).lower()
            if due_at and ("dueat" in err_low or "customscheduled" in err_low):
                q_cand = {k: v for k, v in cand.items() if k != "dueAt"}
                q_cand["mode"] = "addToQueue"
                try:
                    out = _attempt(q_cand)
                    if not out.get("message"):
                        return out
                    last_err = out["message"]
                except Exception as exc2:
                    last_err = exc2
                    err_low = str(exc2).lower()
            if any(k in err_low for k in ("got invalid value", "metadata", "shouldsharetofeed", "posttype")):
                continue
            raise

    if isinstance(last_err, Exception):
        raise last_err
    return {"message": str(last_err or "Errore sconosciuto creazione post Buffer")}


def relaunch_releases_on_buffer(releases, already_processed_urls, get_gmail_service_fn, accounts_tokens_map, send_telegram_fn=None, allowed_services=None, service_results=None):
    """Pubblica su Buffer (Instagram + Threads) la Promo Card DistroKid + link Spotify per ogni nuova uscita."""
    tok_a = os.environ.get("BUFFER_API_TOKEN", "").strip()
    tok_b = channels.buffer_token("channel_b")
    posted_count = 0
    channels_cache = {}

    for rel in releases or []:
        spotify_url = rel.get("spotify_url", "").strip()
        if not spotify_url or spotify_url in already_processed_urls:
            continue

        artist = rel.get("artist", channels.A())
        is_channel_b = channels.is_b(artist)
        active_token = tok_b if is_channel_b else tok_a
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

        with nb.use_buffer_token(active_token):
            if active_token in channels_cache:
                buffer_channels = channels_cache[active_token]
            else:
                try:
                    buffer_channels = nb.get_buffer_channels()
                    channels_cache[active_token] = buffer_channels
                except Exception as e:
                    print(f"[!] Errore lettura canali Buffer per {artist}: {e}")
                    continue

            copies = build_relaunch_copies(rel)
            outcomes = []

            target_svcs = set(allowed_services) if allowed_services else {"instagram", "threads"}
            for ch in buffer_channels:
                svc = str(ch.get("service", "")).lower()
                if svc not in target_svcs or svc not in copies:
                    continue
                booked_ch = nb.get_buffer_scheduled_datetimes(ch.get("organizationId", ""), ch["id"])
                due_utc, due_lbl = smart_scheduler.compute_best_schedule(
                    svc, artist=artist, market="Italian", min_lead_hours=1.0, booked_datetimes_utc=booked_ch
                )
                vid_url = find_release_video_url_on_drive(rel.get("title", "")) if svc in ("instagram", "tiktok") else ""
                if svc == "tiktok":
                    if not vid_url:
                        continue
                    try:
                        res = _create_reel_video_post(ch["id"], "tiktok", copies["tiktok"], vid_url, due_at=due_utc)
                        if not res.get("message"):
                            outcomes.append(f"✅ tiktok (video, {due_lbl})")
                            posted_count += 1
                            if isinstance(service_results, dict):
                                service_results.setdefault(spotify_url, {})[svc] = True
                    except Exception as tt_err:
                        print(f"[!] Buffer Relaunch (tiktok video): {tt_err}")
                    continue
                if svc == "instagram" and vid_url:
                    ig_match = nb.find_confident_instagram_audio(ch["id"], rel.get("title", ""), artist)
                    ig_aid = str(ig_match.get("id") or "") if ig_match else ""
                    try:
                        res = _create_reel_video_post(ch["id"], "instagram", copies["instagram"], vid_url, due_at=due_utc, audio_id=ig_aid)
                        if not res.get("message"):
                            outcomes.append(f"✅ instagram (Reel{'+audio' if ig_aid else ''}, {due_lbl})")
                            posted_count += 1
                            if isinstance(service_results, dict):
                                service_results.setdefault(spotify_url, {})[svc] = True
                            continue
                    except Exception as ig_v_err:
                        print(f"[!] Instagram Reel fallback a Promo Card: {ig_v_err}")
                if svc == "instagram" and not image_url:
                    outcomes.append("⚠️ instagram (no Promo Card)")
                    continue
                try:
                    res = _create_image_or_text_post(ch["id"], svc, copies[svc], image_url=image_url, due_at=due_utc)
                except Exception as ch_err:
                    outcomes.append(f"❌ {svc}")
                    print(f"[!] Buffer Relaunch ({svc}): {ch_err}")
                    continue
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
