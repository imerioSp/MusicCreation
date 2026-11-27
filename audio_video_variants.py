import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

import smart_scheduler

ENABLE_BONUS_VARIANTS = os.environ.get("ENABLE_BONUS_VARIANTS", "1").strip().lower() not in ("0", "false", "no", "off")


def _run_ffmpeg(cmd: list[str], label: str = "ffmpeg") -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        err_tail = (proc.stderr or proc.stdout or "").strip()[-400:]
        raise RuntimeError(f"{label} fallito (rc={proc.returncode}): {err_tail}")


def select_hero_variant(genre: str) -> str:
    """Seleziona la variante video principale in base al genere musicale."""
    g = str(genre or "").lower()
    if any(k in g for k in ("phonk", "funk", "drift", "trap", "drill", "dark")):
        return "slowed_reverb"
    return "sped_up"


def variant_display_label(variant_kind: str) -> str:
    return "Slowed + Reverb" if variant_kind == "slowed_reverb" else "Sped Up"


def create_slowed_reverb_wav(wav_path: str, out_path: str, speed_ratio: float = 0.84) -> str:
    """Genera versione Slowed + Reverb (WAV 24-bit 44.1kHz, -11 LUFS, limiter -1dBTP) a costo AI 0."""
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    af = (
        f"asetrate=44100*{speed_ratio:.3f},aresample=44100,"
        "equalizer=f=75:t=q:w=1.0:g=2.0,"
        "highshelf=f=9000:g=-1.5,"
        "aecho=0.80:0.85:55|85:0.32|0.22,"
        "loudnorm=I=-11:TP=-1.0:LRA=11,"
        "alimiter=limit=0.95"
    )
    _run_ffmpeg(
        [
            ffmpeg_exe, "-y",
            "-i", wav_path,
            "-vn",
            "-af", af,
            "-ar", "44100",
            "-ac", "2",
            "-c:a", "pcm_s24le",
            out_path,
        ],
        label="Variant slowed_reverb WAV",
    )
    print(f"-> Variante 'slowed_reverb' (24-bit) salvata in: {out_path}")
    return out_path


def create_sped_up_wav(wav_path: str, out_path: str, speed_ratio: float = 1.12) -> str:
    """Genera versione Sped Up (WAV 24-bit 44.1kHz, -11 LUFS, limiter -1dBTP) a costo AI 0."""
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    af = (
        f"asetrate=44100*{speed_ratio:.3f},aresample=44100,"
        "equalizer=f=3500:t=q:w=1.2:g=1.5,"
        "loudnorm=I=-11:TP=-1.0:LRA=11,"
        "alimiter=limit=0.95"
    )
    _run_ffmpeg(
        [
            ffmpeg_exe, "-y",
            "-i", wav_path,
            "-vn",
            "-af", af,
            "-ar", "44100",
            "-ac", "2",
            "-c:a", "pcm_s24le",
            out_path,
        ],
        label="Variant sped_up WAV",
    )
    print(f"-> Variante 'sped_up' (24-bit) salvata in: {out_path}")
    return out_path


def generate_zero_cost_audio_variants(
    wav_path: str,
    song_slug: str,
    genre: str,
    destination_folder: str,
) -> dict:
    """Genera i master 24-bit Slowed + Reverb e Sped Up (riutilizzando eventuali file gia creati)."""
    result = {"hero_kind": select_hero_variant(genre), "variants": {}}
    if not wav_path or not os.path.exists(wav_path):
        return result

    os.makedirs(destination_folder, exist_ok=True)
    sr_path = os.path.join(destination_folder, f"{song_slug}_slowed_reverb_24bit.wav")
    su_path = os.path.join(destination_folder, f"{song_slug}_sped_up_24bit.wav")

    try:
        if not os.path.exists(sr_path):
            create_slowed_reverb_wav(wav_path, sr_path)
        result["variants"]["slowed_reverb"] = sr_path
    except Exception as e:
        print(f"[!] Errore generazione slowed_reverb WAV: {e}")

    try:
        if not os.path.exists(su_path):
            create_sped_up_wav(wav_path, su_path)
        result["variants"]["sped_up"] = su_path
    except Exception as e:
        print(f"[!] Errore generazione sped_up WAV: {e}")

    return result


def _load_bold_font(size: int):
    font_candidates = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/system/fonts/Roboto-Bold.ttf",
    )
    for fp in font_candidates:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                continue
    return ImageFont.load_default()


def render_variant_thumbnail_16x9(
    source_image_path: str,
    output_path: str,
    variant_kind: str,
    display_title: str = "",
) -> str:
    """Crea una miniatura 16:9 (1280x720) color-graded con badge Slowed+Reverb / Sped Up (costo AI 0)."""
    if not source_image_path or not os.path.exists(source_image_path):
        raise FileNotFoundError(f"Immagine sorgente mancante: {source_image_path}")

    img = Image.open(source_image_path).convert("RGB")
    target_w, target_h = 1280, 720

    # Fit/crop pulito a 16:9 senza distorsioni
    src_ratio = img.width / float(max(1, img.height))
    dst_ratio = target_w / float(target_h)
    if abs(src_ratio - dst_ratio) > 0.02:
        if src_ratio > dst_ratio:
            new_w = int(img.height * dst_ratio)
            left = (img.width - new_w) // 2
            img = img.crop((left, 0, left + new_w, img.height))
        else:
            new_h = int(img.width / dst_ratio)
            top = (img.height - new_h) // 2
            img = img.crop((0, top, img.width, top + new_h))
    img = img.resize((target_w, target_h), Image.Resampling.LANCZOS)

    # Color grading tematico
    if variant_kind == "slowed_reverb":
        img = ImageEnhance.Brightness(img).enhance(0.84)
        img = ImageEnhance.Contrast(img).enhance(1.16)
        tint = Image.new("RGB", (target_w, target_h), (48, 22, 96))
        img = Image.blend(img, tint, 0.24)
        badge_bg = (96, 40, 210, 235)
        badge_border = (165, 220, 255, 255)
        badge_text = "SLOWED + REVERB"
    else:
        img = ImageEnhance.Color(img).enhance(1.22)
        img = ImageEnhance.Contrast(img).enhance(1.15)
        tint = Image.new("RGB", (target_w, target_h), (210, 35, 120))
        img = Image.blend(img, tint, 0.14)
        badge_bg = (230, 38, 100, 235)
        badge_border = (255, 230, 90, 255)
        badge_text = "SPED UP ⚡"

    rgba = img.convert("RGBA")
    overlay = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # Badge in alto a destra (lascia 100% libera la safe zone timestamp in basso a destra)
    font_badge = _load_bold_font(40)
    bbox = draw.textbbox((0, 0), badge_text, font=font_badge)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pad_x, pad_y = 28, 16
    x2 = target_w - 36
    x1 = x2 - tw - (pad_x * 2)
    y1 = 32
    y2 = y1 + th + (pad_y * 2)

    draw.rounded_rectangle([x1, y1, x2, y2], radius=16, fill=badge_bg, outline=badge_border, width=3)
    draw.text((x1 + pad_x, y1 + pad_y - bbox[1]), badge_text, font=font_badge, fill=(255, 255, 255, 255))

    # Se la sorgente era una cover quadrata senza testo, aggiunge una fascia titolo sobria in basso a sinistra
    if display_title and "thumb_16x9" not in os.path.basename(source_image_path).lower():
        font_title = _load_bold_font(54)
        clean_t = " ".join(str(display_title).split()).upper()[:28]
        tb = draw.textbbox((0, 0), clean_t, font=font_title)
        draw.rounded_rectangle([36, target_h - 135, min(target_w - 220, 88 + (tb[2] - tb[0])), target_h - 45], radius=14, fill=(10, 10, 18, 200))
        draw.text((58, target_h - 122), clean_t, font=font_title, fill=(255, 255, 255, 255))

    final_img = Image.alpha_composite(rgba, overlay).convert("RGB")
    final_img.save(output_path, "JPEG", quality=93, optimize=True)
    print(f"-> Miniatura variante 16:9 salvata in: {output_path}")
    return output_path


def render_variant_video_16x9(variant_thumb_path: str, variant_wav_path: str, output_path: str) -> str:
    """Renderizza il video 16:9 1080p della variante in pochi secondi con ffmpeg (-tune stillimage)."""
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    _run_ffmpeg(
        [
            ffmpeg_exe, "-y",
            "-loop", "1",
            "-framerate", "24",
            "-i", variant_thumb_path,
            "-i", variant_wav_path,
            "-vf", "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,format=yuv420p",
            "-c:v", "libx264",
            "-tune", "stillimage",
            "-preset", "veryfast",
            "-crf", "20",
            "-c:a", "aac",
            "-b:a", "320k",
            "-shortest",
            "-movflags", "+faststart",
            output_path,
        ],
        label="Render Variant 16:9 MP4",
    )
    print(f"-> Video variante 16:9 salvato in: {output_path}")
    return output_path


def find_secondary_hook_start_time(
    bass_env,
    primary_start_sec: float,
    fps: int = 60,
    clip_duration: float = 18.0,
    min_separation_sec: float = 20.0,
) -> float | None:
    """Trova il 2o punto di picco energetico ben separato da Clip A; restituisce None se il brano e troppo corto."""
    arr = np.asarray(bass_env, dtype=np.float64)
    n = len(arr)
    if n == 0 or fps <= 0:
        return None

    total_dur = n / float(fps)
    if total_dur < clip_duration + 14.0:
        return None

    win = max(1, int(clip_duration * fps))
    if win >= n:
        return None

    cumsum = np.cumsum(np.insert(arr, 0, 0.0))
    window_sums = cumsum[win:] - cumsum[:-win]
    if len(window_sums) == 0:
        return None

    min_idx = min(int(2 * fps), len(window_sums) - 1)
    eff_sep = float(min_separation_sec)
    if total_dur < clip_duration + eff_sep + 4.0:
        eff_sep = max(12.0, total_dur - clip_duration - 4.0)

    p_idx = int(round(float(primary_start_sec) * fps))
    sep_frames = int(round(eff_sep * fps))

    valid_mask = np.ones(len(window_sums), dtype=bool)
    valid_mask[:min_idx] = False
    lo = max(0, p_idx - sep_frames)
    hi = min(len(window_sums), p_idx + sep_frames + 1)
    valid_mask[lo:hi] = False

    if not np.any(valid_mask):
        return None

    masked_scores = np.where(valid_mask, window_sums, -np.inf)
    best_idx = int(np.argmax(masked_scores))
    if not np.isfinite(masked_scores[best_idx]):
        return None
    return round(best_idx / float(fps), 2)


def create_secondary_short_clip(
    vertical_video_path: str,
    bass_env,
    primary_start_sec: float,
    fps: int,
    output_path: str,
    clip_duration: float = 18.0,
    min_separation_sec: float = 20.0,
) -> tuple[str | None, float | None]:
    """Taglia la 2a clip 9:16 da un'altra sezione ad alta energia del brano (Clip B)."""
    if not vertical_video_path or not os.path.exists(vertical_video_path):
        return None, None

    sec_start = find_secondary_hook_start_time(
        bass_env,
        primary_start_sec=primary_start_sec,
        fps=fps,
        clip_duration=clip_duration,
        min_separation_sec=min_separation_sec,
    )
    if sec_start is None:
        print("ℹ️ Brano troppo corto per una 2a clip distinta: salto Clip B 9:16.")
        return None, None

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    fade_out_start = max(0.0, clip_duration - 0.6)
    _run_ffmpeg(
        [
            ffmpeg_exe, "-y",
            "-ss", str(sec_start),
            "-t", str(clip_duration),
            "-i", vertical_video_path,
            "-vf", f"fade=t=in:st=0:d=0.3,fade=t=out:st={fade_out_start}:d=0.6",
            "-af", f"afade=t=in:st=0:d=0.3,afade=t={fade_out_start}:d=0.6" if False else f"afade=t=in:st=0:d=0.3,afade=t=out:st={fade_out_start}:d=0.6",
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "18",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "320k",
            "-movflags", "+faststart",
            output_path,
        ],
        label="Phase 5 Short Clip B 18s",
    )
    print(f"-> Short Clip B 18s (da {sec_start}s, separata da Clip A @{primary_start_sec}s) salvata in: {output_path}")
    return output_path, sec_start


def generate_bonus_video_pack(
    audio_path: str,
    image_path: str,
    thumbnails: dict | None,
    song_data: dict,
    genre: str,
    destination_folder: str,
) -> dict:
    """Orchestra a costo AI 0 i WAV Slowed+Reverb / Sped Up + cover e video 16:9 della Hero Variant."""
    pack = {
        "hero_kind": select_hero_variant(genre),
        "audio_variants": {},
        "variant_thumb_path": "",
        "variant_video_path": "",
        "clip_b_path": os.path.join(destination_folder, f"{song_data['slug']}_short_clipB_18s_9x16.mp4"),
    }
    if not os.path.exists(pack["clip_b_path"]):
        pack["clip_b_path"] = ""

    if not ENABLE_BONUS_VARIANTS:
        return pack

    av = generate_zero_cost_audio_variants(audio_path, song_data["slug"], genre, destination_folder)
    pack["hero_kind"] = av["hero_kind"]
    pack["audio_variants"] = av["variants"]

    hero_wav = av["variants"].get(av["hero_kind"])
    if not hero_wav or not os.path.exists(hero_wav):
        return pack

    src_img = (thumbnails or {}).get("16x9") or image_path
    if not src_img or not os.path.exists(src_img):
        return pack

    thumb_out = os.path.join(destination_folder, f"{song_data['slug']}_{av['hero_kind']}_thumb_16x9.jpg")
    vid_out = os.path.join(destination_folder, f"{song_data['slug']}_{av['hero_kind']}_16x9.mp4")

    try:
        render_variant_thumbnail_16x9(src_img, thumb_out, av["hero_kind"], display_title=song_data.get("display_title", ""))
        render_variant_video_16x9(thumb_out, hero_wav, vid_out)
        pack["variant_thumb_path"] = thumb_out
        pack["variant_video_path"] = vid_out
    except Exception as e:
        print(f"[!] Errore rendering video/cover variante {av['hero_kind']}: {e}")

    return pack


def upload_bonus_assets_to_youtube(
    bonus_pack: dict,
    song_data: dict,
    genre: str,
    market: str,
    destination_folder: str,
    *,
    get_youtube_service_fn,
    upload_single_video_fn,
    add_to_playlist_fn,
    resolve_lang_code_fn,
    format_tags_fn,
    media_upload_cls,
) -> dict:
    """Carica e programma su YouTube Clip B (+3gg) e Hero Variant 16:9 (+4gg) garantendo gap >= 24h."""
    out = {"video_ids": [], "links": [], "clip_b_publish_at": "", "variant_publish_at": ""}
    if not ENABLE_BONUS_VARIANTS or not bonus_pack:
        return out

    clip_b_path = bonus_pack.get("clip_b_path") or ""
    var_vid_path = bonus_pack.get("variant_video_path") or ""
    if not (clip_b_path and os.path.exists(clip_b_path)) and not (var_vid_path and os.path.exists(var_vid_path)):
        return out

    youtube, channel_label = get_youtube_service_fn(genre)
    if not youtube:
        return out

    # Legge schedule_info.json e youtube_links.txt esistenti per ancorare le date +3gg/+4gg e il cross-link
    sched_path = Path(destination_folder) / "schedule_info.json"
    sched_info = {}
    if sched_path.is_file():
        try:
            sched_info = json.loads(sched_path.read_text(encoding="utf-8"))
        except Exception:
            sched_info = {}

    orig_long_url = ""
    yt_links_path = Path(destination_folder) / "youtube_links.txt"
    if yt_links_path.is_file():
        for line in yt_links_path.read_text(encoding="utf-8").splitlines():
            if "https://youtu.be/" in line:
                orig_long_url = "https://youtu.be/" + line.split("https://youtu.be/", 1)[1].strip().split()[0]
                break

    tz = smart_scheduler.resolve_timezone(market or "Italian")
    ch_sched = smart_scheduler.analyze_youtube_channel_schedule(youtube, tz)
    booked: list[datetime] = list(ch_sched.get("booked_datetimes") or [])

    base_anchor = (
        smart_scheduler.parse_utc_iso(sched_info.get("youtube_publish_at", ""))
        or datetime.now(timezone.utc)
    )
    if base_anchor and base_anchor not in booked:
        booked.append(base_anchor)
    short_anchor = smart_scheduler.parse_utc_iso(sched_info.get("youtube_short_publish_at", ""))
    if short_anchor and short_anchor not in booked:
        booked.append(short_anchor)
    booked.sort()

    lang_code = resolve_lang_code_fn(market)
    display_title = str(song_data.get("display_title") or song_data.get("slug") or "Track").strip()
    style = str(song_data.get("style") or genre).strip()
    base_tags = list(song_data.get("youtube_tags") or [style.lower(), "music", "ai music"])
    base_desc = str(song_data.get("youtube_description") or f"{display_title} — {channel_label}").strip()
    orig_link_line = f"\n\n🎧 Original full track: {orig_long_url}" if orig_long_url else ""

    # 1) Clip B Short 9:16 (+3 giorni dal lancio, gap >= 24h)
    if clip_b_path and os.path.exists(clip_b_path):
        try:
            cb_utc, cb_lbl = smart_scheduler.compute_best_schedule(
                "youtube_short",
                artist=channel_label,
                market=market,
                not_before_utc=base_anchor + timedelta(days=3),
                preferred_local_hour=ch_sched.get("best_hour"),
                preferred_weekdays=ch_sched.get("best_weekdays"),
                booked_datetimes_utc=booked,
                min_gap_hours=24.0,
                search_days=60,
            )
            cb_title = f"{display_title} — Drop Pt. 2 🔥 ({style}) #Shorts"[:100]
            cb_desc = f"{display_title} (Part 2 / Alternate Drop) — {channel_label}{orig_link_line}\n\n#Shorts #music"[:5000]
            cb_tags = format_tags_fn(base_tags + ["shorts", "part 2", "drop"])
            vid_cb = upload_single_video_fn(
                youtube, clip_b_path, cb_title, cb_desc, cb_tags,
                privacy="private", publish_at=cb_utc, contains_ai=True,
                lang_code=lang_code, notify_subscribers=False, enable_monetization=True,
            )
            pl_cb = add_to_playlist_fn(youtube, vid_cb, song_data, channel_label)
            pl_s = f" | 📂 {pl_cb}" if pl_cb else ""
            out["video_ids"].append(vid_cb)
            out["links"].append(f"📱 Short Clip B ({channel_label} • ⏰ {cb_lbl}{pl_s}): https://youtube.com/shorts/{vid_cb}")
            out["clip_b_publish_at"] = cb_utc
            cb_dt = smart_scheduler.parse_utc_iso(cb_utc)
            if cb_dt:
                booked.append(cb_dt)
                booked.sort()
        except Exception as e:
            print(f"[!] Errore upload YouTube Clip B: {e}")

    # 2) Hero Variant 16:9 (Slowed + Reverb o Sped Up, +4 giorni dal lancio, gap >= 24h)
    if var_vid_path and os.path.exists(var_vid_path):
        try:
            v_kind = bonus_pack.get("hero_kind") or select_hero_variant(genre)
            v_lbl_name = variant_display_label(v_kind)
            var_utc, var_lbl = smart_scheduler.compute_best_schedule(
                "youtube",
                artist=channel_label,
                market=market,
                not_before_utc=base_anchor + timedelta(days=4),
                preferred_local_hour=ch_sched.get("best_hour"),
                preferred_weekdays=ch_sched.get("best_weekdays"),
                booked_datetimes_utc=booked,
                min_gap_hours=24.0,
                search_days=60,
            )
            extra_kw = ["slowed", "slowed and reverb", "slowed reverb", "night drive"] if v_kind == "slowed_reverb" else ["sped up", "nightcore", "tiktok sped up", "fast version"]
            tag_hash = "#slowedandreverb #slowed" if v_kind == "slowed_reverb" else "#spedup #nightcore"
            var_title = f"{display_title} ({v_lbl_name}) | {style}"[:100]
            var_desc = (
                f"{display_title} — Official {v_lbl_name} Version by {channel_label}.{orig_link_line}\n\n"
                f"{base_desc[:1200]}\n\n{tag_hash}"
            )[:5000]
            var_tags = format_tags_fn(base_tags + extra_kw)
            vid_var = upload_single_video_fn(
                youtube, var_vid_path, var_title, var_desc, var_tags,
                privacy="private", publish_at=var_utc, contains_ai=True,
                lang_code=lang_code, notify_subscribers=False, enable_monetization=True,
            )
            thumb_p = bonus_pack.get("variant_thumb_path") or ""
            if thumb_p and os.path.exists(thumb_p):
                try:
                    youtube.thumbnails().set(
                        videoId=vid_var,
                        media_body=media_upload_cls(thumb_p, mimetype="image/jpeg"),
                    ).execute()
                    print(f"-> Miniatura variante ({v_lbl_name}) caricata su YouTube per {vid_var}")
                except Exception as te:
                    print(f"[!] Miniatura variante non caricata su {vid_var}: {te}")

            pl_v = add_to_playlist_fn(youtube, vid_var, song_data, channel_label)
            pl_s = f" | 📂 {pl_v}" if pl_v else ""
            out["video_ids"].append(vid_var)
            out["links"].append(f"🎛️ {v_lbl_name} 16:9 ({channel_label} • ⏰ {var_lbl}{pl_s}): https://youtu.be/{vid_var}")
            out["variant_publish_at"] = var_utc
        except Exception as e:
            print(f"[!] Errore upload YouTube Hero Variant: {e}")

    # Aggiorna youtube_links.txt e schedule_info.json
    if out["links"]:
        try:
            with open(yt_links_path, "a", encoding="utf-8") as lf:
                lf.write("\n" + "\n".join(out["links"]) + "\n")
        except Exception:
            pass

    if out["clip_b_publish_at"] or out["variant_publish_at"]:
        try:
            if out["clip_b_publish_at"]:
                sched_info["bonus_clip_b_publish_at"] = out["clip_b_publish_at"]
            if out["variant_publish_at"]:
                sched_info["bonus_variant_publish_at"] = out["variant_publish_at"]
                sched_info["bonus_variant_kind"] = bonus_pack.get("hero_kind", "")
            sched_path.write_text(json.dumps(sched_info, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    return out
