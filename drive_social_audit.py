"""
Scansiona le cartelle Google Drive configurate (`suno_viral_agent` e `Suno_Viral_Agent`),
verifica quali contenuti video sono pronti ma non ancora pubblicati/programmati su
TikTok, Instagram Reels e/o YouTube Shorts, calcola gli slot ottimali (0 token AI)
e invia su Telegram proposte interattive con pulsanti 1-tap.
"""
from __future__ import annotations
import channels
import audit_cooldown

import hashlib
import html
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import notion_client
import notify_buffer as nb
import smart_scheduler
from core_utils import atomic_write_json, load_json_safe, send_telegram_resilient
from drive_social_apply import is_translation_video
from state_paths import state_path
from scripts import workflow_handoff

PROPOSALS_FILE = state_path("drive_social_proposals.json")
HISTORY_FILE = state_path("drive_social_history.json")
CHECKPOINT_FILE = state_path("drive_social_audit_checkpoint.json")
DEFAULT_DRIVE_ROOTS = ("suno_viral_agent", "Suno_Viral_Agent")
IGNORED_SUBFOLDERS = {"promo_cards", "archive", "tmp", "backup"}

_DATE_PREFIX_RE = re.compile(r"^(?:\d{1,2}_)?(20\d{2}-\d{2}-\d{2})(?:_\d{4})?_(.+)$")


def get_drive_roots() -> list[str]:
    raw = os.environ.get("DRIVE_SOCIAL_ROOTS", "").strip()
    if raw:
        return [r.strip().strip("/") for r in raw.split(",") if r.strip()]
    return list(DEFAULT_DRIVE_ROOTS)


def _norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")[:64]


def _short_id(raw: str) -> str:
    return "ds" + hashlib.sha1(raw.encode("utf-8", errors="ignore"), usedforsecurity=False).hexdigest()[:10]


def _detect_artist(folder_name: str, file_name: str = "", extra_text: str = "") -> str:
    blob = f"{folder_name} {file_name} {extra_text}".lower()
    if channels.is_b(blob) or any(k in blob for k in ("phonk", "funk", "mandelao", "drift")):
        if not channels.mentions(blob, channels.PRIMARY) and "traduz" not in blob and "adattamento" not in blob:
            return channels.B()
    if channels.is_b(blob):
        return channels.B()
    return channels.A()


def _human_title(raw_name: str) -> str:
    stem = Path(raw_name).stem
    m = _DATE_PREFIX_RE.match(stem)
    if m:
        stem = m.group(2)
    stem = re.sub(r"(?:_short_18s|_short_clipB_18s|_tiktok|_9x16|_16x9|_youtube|_lyric_video_1920x1080)$", "", stem, flags=re.IGNORECASE)
    return stem.replace("_", " ").replace("-", " ").strip().title() or raw_name


def _rclone_lsjson(remote_path: str, *, dirs_only: bool = False, files_only: bool = False) -> list[dict]:
    cmd = ["rclone", "lsjson", remote_path]
    if dirs_only:
        cmd.append("--dirs-only")
    elif files_only:
        cmd.append("--files-only")
    raw = subprocess.check_output(cmd, text=True, timeout=30)
    data = json.loads(raw)
    return data if isinstance(data, list) else []


def _rclone_cat(remote_path: str, max_chars: int = 4000) -> str:
    try:
        raw = subprocess.check_output(["rclone", "cat", remote_path], text=True, timeout=20)
        return raw[:max_chars]
    except Exception:
        return ""


def _parse_captions_from_pack(pack_text: str, title: str, artist: str) -> dict[str, str]:
    def _extract(header: str) -> str:
        m = re.search(rf"=== {re.escape(header)} ===\s*(.*?)(?=\n=== |\Z)", pack_text, re.DOTALL)
        return m.group(1).strip() if m else ""

    is_channel_b = channels.is_b(artist)
    if is_channel_b:
        default_tags = f"#brazilianphonk {channels.hashtag(channels.SECONDARY)} #italianphonk #gymmusic"
        tt_fallback = f"POV: parte il drop di {title} all'ultima serie 💀🔥\nNormale o Slowed + Reverb? 👇\n\n{default_tags}"
        ig_fallback = f"🔥 {title} — {artist}!\n💾 Salva questo audio per il prossimo workout • ascoltala dal link in bio (/go/{channels.slug(channels.SECONDARY)})!\n\n{default_tags}"
    else:
        default_tags = f"#aimusic #eurodance {channels.hashtag(channels.PRIMARY)} #dancemusic"
        tt_fallback = f"Quando {title} ti resta in testa tutto il giorno 😂🚀\nQuale lingua o meme vuoi dopo? 👇\n\n#aimusic #eurodance #mememusic {channels.hashtag(channels.PRIMARY)}"
        ig_fallback = f"🚀 {title} — {artist}!\n💾 Salva questo audio e ascolta il brano completo dal link in bio (/go/{channels.slug(channels.PRIMARY)})!\n\n{default_tags}"

    tt_raw = _extract("TIKTOK CAPTION") or _extract("TIKTOK / REELS CAPTION") or tt_fallback
    ig_raw = _extract("INSTAGRAM REELS CAPTION") or _extract("TIKTOK / REELS CAPTION") or ig_fallback

    # Supporta anche SEO_pack_*.txt (es. cartelle di Suno_Viral_Agent)
    yt_title = title
    m_yt = re.search(r"TITOLO SHORT\s*\(9:16\)\s*:\s*\n([^\n]+)", pack_text)
    if m_yt:
        yt_title = m_yt.group(1).strip()
    elif _extract("YOUTUBE TITLES"):
        first_t = _extract("YOUTUBE TITLES").splitlines()[0].strip()
        yt_title = re.sub(r"^\d+\.\s*", "", first_t).strip() or title

    yt_desc = _extract("YOUTUBE DESCRIPTION") or f"{title} — {artist}. Musica generata con AI.\n\n{default_tags}"
    return {
        "tiktok": nb.sanitize_social_copy(tt_raw, "tiktok"),
        "instagram": nb.sanitize_social_copy(ig_raw, "instagram"),
        "yt_title": yt_title[:95],
        "yt_description": yt_desc[:4500],
    }


def extract_candidates_from_folder(
    root_name: str,
    folder_name: str,
    files: list[dict],
    *,
    read_text_fn=None,
) -> list[dict[str, Any]]:
    """
    Analizza i file di una sottocartella Drive e produce 1 o piu' candidati pubblicabili:
    - Cartella singolo brano (con short_18s / tiktok / 9x16) -> 1 candidato con copy/metadati
    - Cartella batch lancio (piu' .mp4 indipendenti senza social_pack unico) -> 1 candidato per clip .mp4
    """
    if folder_name.lower() in IGNORED_SUBFOLDERS:
        return []

    mp4s = [f for f in files if str(f.get("Name", "")).lower().endswith((".mp4", ".mov"))]
    if not mp4s:
        return []

    # Cerca file di contesto testuale
    pack_file = next(
        (
            f
            for f in files
            if str(f.get("Name", "")).lower().endswith(".txt")
            and any(k in str(f.get("Name", "")).lower() for k in ("social_pack", "seo_pack"))
        ),
        None,
    )
    yt_links_file = next(
        (f for f in files if str(f.get("Name", "")).lower() == "youtube_links.txt"), None
    )
    sched_file = next(
        (f for f in files if str(f.get("Name", "")).lower() == "schedule_info.json"), None
    )
    cover_file = nb.find_drive_file(files, ("cover", "thumb_9x16", "thumb_16x9"), (".jpg", ".jpeg", ".png"))

    pack_txt = ""
    yt_links_txt = ""
    sched_info: dict = {}
    if callable(read_text_fn):
        if pack_file:
            pack_txt = read_text_fn(f"gdrive:{root_name}/{folder_name}/{pack_file['Name']}")
        if yt_links_file:
            yt_links_txt = read_text_fn(f"gdrive:{root_name}/{folder_name}/{yt_links_file['Name']}")
        if sched_file:
            raw_sc = read_text_fn(f"gdrive:{root_name}/{folder_name}/{sched_file['Name']}")
            try:
                sched_info = json.loads(raw_sc) if raw_sc.strip() else {}
            except Exception:
                sched_info = {}

    # Determina se e' una cartella batch di clip indipendenti (es. "<canale> TikTok lancio ...")
    is_batch_folder = (
        len(mp4s) >= 3
        and not pack_file
        and not any("youtube_16x9" in str(f.get("Name", "")).lower() for f in mp4s)
        and all(_DATE_PREFIX_RE.match(Path(str(f.get("Name", ""))).stem) for f in mp4s[:3])
    )

    if is_batch_folder:
        out: list[dict[str, Any]] = []
        for clip in sorted(mp4s, key=lambda x: str(x.get("Name", ""))):
            cname = str(clip.get("Name", ""))
            title = _human_title(cname)
            artist = _detect_artist(folder_name, cname)
            key = _norm_key(f"{root_name}/{folder_name}/{cname}")
            copies = _parse_captions_from_pack("", title, artist)
            candidate = {
                "id": _short_id(key),
                "dedup_key": key,
                "root": root_name,
                "folder": folder_name,
                "title": title,
                "artist": artist,
                "video_name": cname,
                "video_remote_path": f"gdrive:{root_name}/{folder_name}/{cname}",
                "video_drive_id": str(clip.get("ID") or ""),
                "cover_remote_path": "",
                "has_existing_yt_short": False,
                "copies": copies,
                "video_kind": "short",
                "youtube_video_name": "",
                "youtube_video_remote_path": "",
                "youtube_video_drive_id": "",
            }
            candidate["is_translation"] = is_translation_video(candidate)
            out.append(candidate)
        return out

    # Cartella brano singola: preferisce il video verticale 9:16, con fallback al 16:9 YouTube.
    short_vid = nb.find_drive_file(
        mp4s,
        ("short_18s", "tiktok", "9x16", "short_clipb"),
        (".mp4", ".mov"),
        allow_fallback=False,
    )
    youtube_vid = nb.find_drive_file(
        mp4s,
        ("16x9", "youtube", "1920x1080", "lyric_video"),
        (".mp4", ".mov"),
        allow_fallback=False,
    )
    if not short_vid and not youtube_vid and len(mp4s) == 1:
        youtube_vid = mp4s[0]
    if not short_vid and not youtube_vid:
        return []

    primary_vid = short_vid or youtube_vid
    title = _human_title(folder_name)
    artist = str(sched_info.get("artist") or "").strip() or _detect_artist(
        folder_name, str(primary_vid.get("Name", "")), pack_txt
    )
    has_yt_short = "youtube.com/shorts/" in yt_links_txt.lower()
    copies = _parse_captions_from_pack(pack_txt, title, artist)
    key = _norm_key(f"{root_name}/{folder_name}/{primary_vid.get('Name', '')}")

    candidate = {
        "id": _short_id(key),
        "dedup_key": key,
        "root": root_name,
        "folder": folder_name,
        "title": title,
        "artist": artist,
        "video_name": str(primary_vid.get("Name", "")),
        "video_remote_path": f"gdrive:{root_name}/{folder_name}/{primary_vid.get('Name', '')}",
        "video_drive_id": str(primary_vid.get("ID") or ""),
        "cover_remote_path": (
            f"gdrive:{root_name}/{folder_name}/{cover_file['Name']}" if cover_file else ""
        ),
        "has_existing_yt_short": has_yt_short,
        "copies": copies,
        "video_kind": "short" if short_vid else "youtube_full",
        "youtube_video_name": str(youtube_vid.get("Name", "")) if youtube_vid else "",
        "youtube_video_remote_path": (
            f"gdrive:{root_name}/{folder_name}/{youtube_vid.get('Name', '')}" if youtube_vid else ""
        ),
        "youtube_video_drive_id": str(youtube_vid.get("ID") or "") if youtube_vid else "",
    }
    candidate["is_translation"] = is_translation_video(candidate)
    return [candidate]


def check_platform_availability(
    candidate: dict[str, Any],
    history: dict[str, Any],
    available_buffer_services: dict[str, set[str]],
    yt_channels_ready: set[str],
) -> list[str]:
    """Determina su quali piattaforme (tiktok, instagram, youtube_short) possiamo ancora pubblicare."""
    hist_entry = history.get(candidate["dedup_key"]) if isinstance(history, dict) else None
    done = hist_entry.get("published", {}) if isinstance(hist_entry, dict) else {}

    artist_key = "channel_b" if channels.is_b(candidate["artist"]) else "channel_a"
    buf_svcs = available_buffer_services.get(artist_key, set())

    eligible: list[str] = []
    if "tiktok" in buf_svcs and not done.get("tiktok"):
        eligible.append("tiktok")
    if "instagram" in buf_svcs and not done.get("instagram"):
        eligible.append("instagram")
    if (
        artist_key in yt_channels_ready
        and candidate.get("youtube_video_remote_path")
        and not done.get("youtube")
    ):
        eligible.append("youtube")
    if (
        artist_key in yt_channels_ready
        and not candidate.get("has_existing_yt_short")
        and not done.get("youtube_short")
        and candidate.get("video_kind", "short") == "short"
    ):
        eligible.append("youtube_short")
    return eligible


def _detect_available_buffer_services() -> dict[str, set[str]]:
    out: dict[str, set[str]] = {"channel_a": set(), "channel_b": set()}
    token_map = {
        "channel_a": os.environ.get("BUFFER_API_TOKEN", "").strip(),
        "channel_b": channels.buffer_token("channel_b"),
    }
    for key, tok in token_map.items():
        if not tok:
            continue
        with nb.use_buffer_token(tok):
            try:
                for ch in nb.get_buffer_channels():
                    svc = str(ch.get("service", "")).lower()
                    if svc in ("tiktok", "instagram"):
                        out[key].add(svc)
            except Exception as exc:
                print(f"⚠️ Buffer canali ({key}) non leggibili: {exc}")
    return out


def _detect_yt_channels_ready() -> set[str]:
    ready: set[str] = set()
    if os.environ.get("YT_CLIENT_ID") and os.environ.get("YT_CLIENT_SECRET"):
        if os.environ.get(channels.env_name("YT_REFRESH_TOKEN", "channel_a")):
            ready.add("channel_a")
        if os.environ.get(channels.env_name("YT_REFRESH_TOKEN", "channel_b")):
            ready.add("channel_b")
    return ready


def _send_telegram(text: str, reply_markup: dict | None = None) -> None:
    send_telegram_resilient(text, reply_markup=reply_markup, log_prefix="DriveSocialAudit")


def build_proposal_keyboard(proposal_id: str, eligible: list[str]) -> dict:
    row1: list[dict] = []
    if len(eligible) >= 2:
        row1.append({"text": "🚀 Tutti disponibili", "callback_data": f"drvpub:{proposal_id}:all"})
    if "tiktok" in eligible or "instagram" in eligible:
        lbl = "🎵 TikTok + 📸 IG" if ("tiktok" in eligible and "instagram" in eligible) else (
            "🎵 Solo TikTok" if "tiktok" in eligible else "📸 Solo IG Reel"
        )
        row1.append({"text": lbl, "callback_data": f"drvpub:{proposal_id}:social"})
    row2: list[dict] = []
    if "youtube" in eligible:
        row2.append({"text": "▶️ Solo YouTube", "callback_data": f"drvpub:{proposal_id}:youtube"})
    if "youtube_short" in eligible:
        row2.append({"text": "📱 Solo YT Short", "callback_data": f"drvpub:{proposal_id}:ytshort"})
    row2.append({"text": "⏭️ Salta", "callback_data": f"drvpub:{proposal_id}:skip"})
    rows = [r for r in (row1, row2) if r]
    return {"inline_keyboard": rows}


def _compute_social_slots(
    artist: str,
    *,
    booked_datetimes_utc: list | None = None,
    market: str = "Italian",
) -> dict[str, str]:
    """Calcola gli slot social (TikTok/IG) e YouTube Short per un artista."""
    booked = list(booked_datetimes_utc or [])
    social_iso, social_label = smart_scheduler.compute_best_schedule(
        platform="instagram",
        artist=artist,
        market=market,
        booked_datetimes_utc=booked,
    )
    yt_iso, yt_label = smart_scheduler.compute_best_schedule(
        platform="youtube",
        artist=artist,
        market=market,
        booked_datetimes_utc=booked,
        min_gap_hours=24.0,
    )
    return {
        "social_at": social_iso,
        "social_label": social_label,
        "yt_at": yt_iso,
        "yt_label": yt_label,
    }


def _write_json_atomic(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _sync_new_proposal_to_notion(proposal: dict) -> dict:
    """Upsert della nuova proposta su Notion (fail-open) e metadati nel JSON."""
    notion_meta = notion_client.sync_proposal(proposal, publish_status="Proposto")
    if notion_meta:
        proposal.update(notion_meta)
    return proposal


def save_drive_proposal_incremental(
    proposal: dict,
    *,
    proposals_file: str | Path = "drive_social_proposals.json",
) -> dict:
    """Salva o aggiorna immediatamente una singola proposta su disco in modo atomico."""
    if not isinstance(proposal, dict):
        return {}
    p_path = Path(proposals_file)
    existing: list = []
    if p_path.is_file():
        try:
            raw = json.loads(p_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                existing = [x for x in raw if isinstance(x, dict)]
        except Exception:
            existing = []

    rec = dict(proposal)
    rec.setdefault("status", "pending")
    pid = str(rec.get("proposal_id") or rec.get("id") or "").strip()
    ch = str(rec.get("channel") or "").strip().lower()
    vid = str(rec.get("video_id") or "").strip()

    match_idx = -1
    for idx, cur in enumerate(existing):
        cur_pid = str(cur.get("proposal_id") or cur.get("id") or "").strip()
        if pid and cur_pid == pid:
            match_idx = idx
            break
        if ch and vid and str(cur.get("channel") or "").strip().lower() == ch and str(cur.get("video_id") or "").strip() == vid:
            match_idx = idx
            break

    if match_idx >= 0:
        merged = dict(existing[match_idx])
        merged.update(rec)
        existing[match_idx] = merged
        rec = merged
    else:
        existing.append(rec)

    _write_json_atomic(p_path, existing)
    return rec


def run_audit(max_proposals: int = 8) -> list[dict[str, Any]]:
    hop = workflow_handoff.get_continuation_hop()
    max_hops = workflow_handoff.get_max_continuation_hops(default=4)
    soft_budget_s, hard_budget_s = workflow_handoff.resolve_budget_seconds(
        "DRIVE_AUDIT_SOFT_BUDGET_S",
        "DRIVE_AUDIT_HARD_BUDGET_S",
        default_soft_s=540.0,
        default_hard_s=720.0,
    )
    if os.environ.get("TESTING", "").strip() != "1":
        raw_mp = os.environ.get("DRIVE_AUDIT_MAX_PROPOSALS", "").strip()
        if raw_mp.isdigit() and int(raw_mp) > 0:
            max_proposals = int(raw_mp)
    checkpoint_active = (
        soft_budget_s > 0
        or hard_budget_s > 0
        or hop > 0
        or os.path.isfile(CHECKPOINT_FILE)
    )
    cp = workflow_handoff.load_checkpoint(CHECKPOINT_FILE) if checkpoint_active else {}
    scanned_folders = set(cp.get("scanned_folders") or [])
    if cp:
        print(f"♻️ [DriveAudit] Riprendo dal checkpoint (hop={hop}/{max_hops}, cartelle già viste={len(scanned_folders)}).", flush=True)
    roots = get_drive_roots()
    history = load_json_safe(HISTORY_FILE, {})
    if not isinstance(history, dict):
        history = {}
    existing_props = load_json_safe(PROPOSALS_FILE, [])
    if not isinstance(existing_props, list):
        existing_props = []

    pending_keys = {
        p.get("dedup_key")
        for p in existing_props
        if isinstance(p, dict) and p.get("status") in ("pending", "partial")
    }
    recently_modified_keys = (
        audit_cooldown.extract_modified_ids(
            existing_props, id_keys=("dedup_key", "video_id", "post_id"), cooldown_days=7.0
        )
        | audit_cooldown.extract_modified_ids(
            history,
            id_keys=("dedup_key", "video_id", "post_id"),
            cooldown_days=7.0,
            require_modified_status=False,
        )
        | audit_cooldown.load_cross_audit_modified_ids("social", cooldown_days=7.0)
    )
    buf_services = _detect_available_buffer_services()
    yt_ready = _detect_yt_channels_ready()

    new_proposals: list[dict[str, Any]] = []
    paused_exc: workflow_handoff.TimeBudgetExceeded | None = None
    with workflow_handoff.BudgetGuard(soft_budget_s=soft_budget_s, hard_budget_s=hard_budget_s) as budget:
        try:
            for root in roots:
                try:
                    subdirs = _rclone_lsjson(f"gdrive:{root}", dirs_only=True)
                except Exception as exc:
                    print(f"⚠️ Cartella Drive '{root}' non accessibile: {exc}")
                    continue

                subdirs.sort(key=lambda d: str(d.get("ModTime") or d.get("Name") or ""), reverse=True)
                # Le cartelle di traduzioni/adattamenti hanno priorita' sulle altre.
                subdirs.sort(
                    key=lambda d: 0
                    if is_translation_video({"folder": str(d.get("Name") or "")})
                    else 1
                )
                for sd in subdirs[:25]:
                    if len(new_proposals) >= max_proposals:
                        break
                    dname = str(sd.get("Name") or "")
                    if not dname or dname.lower() in IGNORED_SUBFOLDERS:
                        continue
                    folder_key = f"{root}/{dname}"
                    if folder_key in scanned_folders:
                        continue
                    budget.check(f"folder:{folder_key}")
                    try:
                        files = _rclone_lsjson(f"gdrive:{root}/{dname}", files_only=True)
                    except Exception:
                        continue
                    cands = extract_candidates_from_folder(root, dname, files, read_text_fn=_rclone_cat)
                    for cand in cands:
                        if len(new_proposals) >= max_proposals:
                            break
                        budget.check(f"cand:{cand.get('dedup_key', '')}")
                        if cand["dedup_key"] in pending_keys or cand["dedup_key"] in recently_modified_keys:
                            continue
                        eligible = check_platform_availability(cand, history, buf_services, yt_ready)
                        if not eligible:
                            continue

                        slots = _compute_social_slots(cand["artist"])
                        prop = {
                            **cand,
                            "status": "pending",
                            "eligible_platforms": eligible,
                            "suggested_social_at": slots["social_at"],
                            "suggested_social_label": slots["social_label"],
                            "suggested_yt_at": slots["yt_at"],
                            "suggested_yt_label": slots["yt_label"],
                            "created_at": datetime.now(timezone.utc).isoformat(),
                        }
                        existing_props.append(prop)
                        pending_keys.add(cand["dedup_key"])
                        new_proposals.append(prop)
                        _sync_new_proposal_to_notion(prop)
                        save_drive_proposal_incremental(prop, proposals_file=PROPOSALS_FILE)

                        plat_map = {
                            "tiktok": "TikTok",
                            "instagram": "Instagram Reel",
                            "youtube": "YouTube",
                            "youtube_short": "YouTube Short",
                        }
                        plat_str = ", ".join(plat_map.get(p, p) for p in eligible)
                        msg = (
                            f"📁 <b>Contenuto Drive pronto per pubblicazione</b>\n\n"
                            f"🎵 <b>Titolo:</b> {html.escape(prop['title'])}\n"
                            f"🎤 <b>Canale:</b> {html.escape(prop['artist'])}\n"
                            f"📂 <b>Sorgente:</b> <code>{html.escape(prop['root'])}/{html.escape(prop['folder'])}</code>\n"
                            f"🎬 <b>Video:</b> <code>{html.escape(prop['video_name'])}</code>\n"
                            f"📡 <b>Piattaforme disponibili:</b> <b>{html.escape(plat_str)}</b>\n"
                            f"⏰ <b>Slot consigliato:</b> Social {html.escape(prop['suggested_social_label'])} | YT Short {html.escape(prop['suggested_yt_label'])}"
                        )
                        _send_telegram(msg, reply_markup=build_proposal_keyboard(prop["id"], eligible))
                    if len(new_proposals) < max_proposals:
                        scanned_folders.add(folder_key)
                        if checkpoint_active:
                            workflow_handoff.save_checkpoint(CHECKPOINT_FILE, {"hop": hop, "scanned_folders": sorted(scanned_folders)})

        except workflow_handoff.TimeBudgetExceeded as exc:
            paused_exc = exc

    # Non troncare le proposte pending durante la rotazione dello storico.
    pending = [p for p in existing_props if isinstance(p, dict) and p.get("status") in ("pending", "partial")]
    done = [p for p in existing_props if not (isinstance(p, dict) and p.get("status") == "pending")]
    atomic_write_json(PROPOSALS_FILE, pending + done[-120:])

    if paused_exc is not None:
        next_hop = hop + 1
        rem_props = max(1, max_proposals - len(new_proposals))
        if next_hop <= max_hops:
            workflow_handoff.save_checkpoint(
                CHECKPOINT_FILE,
                {"hop": hop, "last_phase": paused_exc.phase, "scanned_folders": sorted(scanned_folders)},
            )
            workflow_handoff.write_github_handoff_outputs(
                needs_continue=True,
                next_hop=next_hop,
                phase=paused_exc.phase,
                extra_outputs={"remaining_proposals": rem_props},
            )
            _send_telegram(
                f"⏳ <b>Drive Social Audit in pausa al limite tempo</b> (hop {hop}/{max_hops}, "
                f"fase <code>{html.escape(paused_exc.phase)}</code>).\n"
                f"Avvio automaticamente la continuazione (hop {next_hop}/{max_hops}, "
                f"fino a {rem_props} proposte rimanenti)..."
            )
        else:
            workflow_handoff.clear_checkpoint(CHECKPOINT_FILE)
            workflow_handoff.write_github_handoff_outputs(
                needs_continue=False,
                next_hop=0,
                phase=paused_exc.phase,
                extra_outputs={"remaining_proposals": 0},
            )
            _send_telegram(
                f"⚠️ <b>Drive Social Audit fermato al limite massimo continuazioni</b> ({max_hops} hop)."
            )
        return new_proposals

    if checkpoint_active:
        workflow_handoff.clear_checkpoint(CHECKPOINT_FILE)
    workflow_handoff.write_github_handoff_outputs(
        needs_continue=False,
        next_hop=0,
        extra_outputs={"remaining_proposals": 0},
    )
    if not new_proposals and hop == 0:
        _send_telegram(
            "📁 <b>Verifica Drive Social completata</b>\n"
            "Nessun nuovo video non pubblicato trovato nelle cartelle Drive configurate."
        )
    elif hop > 0:
        _send_telegram(
            f"✅ <b>Verifica Drive Social completata</b> (continuazione hop {hop}/{max_hops}, "
            f"{len(new_proposals)} nuove proposte in questo step)."
        )
    print(f"✅ Drive Social Audit completato: {len(new_proposals)} nuove proposte inviate.")
    return new_proposals


if __name__ == "__main__":
    run_audit()
