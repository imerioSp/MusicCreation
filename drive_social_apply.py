"""
Applica una proposta approvata da `drive_social_proposals.json`:
- TikTok & Instagram Reels via Buffer (video verticale + audio di riferimento sicuro su IG)
- YouTube Short programmato a >= 24h da altre pubblicazioni sul canale target
Aggiorna `drive_social_history.json` e invia report su Telegram.
"""
from __future__ import annotations

import html
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

import notify_buffer as nb
import smart_scheduler
from core_utils import atomic_write_json, load_json_safe
from state_paths import state_path

PROPOSALS_FILE = state_path("drive_social_proposals.json")
HISTORY_FILE = state_path("drive_social_history.json")


def _send_telegram(text: str) -> None:
    tok = os.environ.get("TELEGRAM_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not tok or not chat:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{tok}/sendMessage",
            json={"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=15,
        )
    except Exception as exc:
        print(f"⚠️ Errore invio Telegram (drive_social_apply): {exc}")


def _ensure_public_drive_url(remote_path: str, drive_id: str) -> str:
    try:
        subprocess.run(["rclone", "link", remote_path], check=False, capture_output=True, text=True, timeout=20)
    except Exception as exc:
        print(f"⚠️ Errore rclone link (drive_social_apply): {exc}")
    if drive_id:
        return f"https://drive.google.com/uc?export=download&id={drive_id}"
    return ""


def _publish_on_buffer(proposal: dict[str, Any], target_services: set[str]) -> dict[str, str]:
    is_itphonk = "itphonk" in str(proposal.get("artist", "")).lower()
    token = (
        os.environ.get("BUFFER_API_ITPHONK", "").strip()
        if is_itphonk
        else os.environ.get("BUFFER_API_TOKEN", "").strip()
    )
    if not token:
        return {s: "token Buffer mancante" for s in target_services}

    nb.BUFFER_API_TOKEN = token
    video_url = _ensure_public_drive_url(proposal["video_remote_path"], proposal.get("video_drive_id", ""))
    if not video_url:
        return {s: "URL video Drive non disponibile" for s in target_services}

    channels = nb.get_buffer_channels()
    results: dict[str, str] = {}
    copies = proposal.get("copies") or {}

    for ch in channels:
        svc = str(ch.get("service", "")).lower()
        if svc not in target_services:
            continue
        ch_id = ch["id"]
        text = copies.get(svc) or copies.get("tiktok") or proposal["title"]

        audio_id = ""
        audio_note = ""
        if svc == "instagram":
            matched = nb.find_confident_instagram_audio(ch_id, proposal["title"], proposal.get("artist", ""))
            if matched and matched.get("id"):
                audio_id = str(matched["id"])
                audio_note = f" + audio '{matched.get('title')}'"

        existing_buf = nb.get_buffer_scheduled_datetimes(ch.get("organizationId", ""), ch_id)
        due_utc, due_lbl = smart_scheduler.compute_best_schedule(
            platform=svc,
            artist=proposal.get("artist", "spim ai project"),
            market="Italian",
            booked_datetimes_utc=existing_buf,
            min_gap_hours=20.0,
        )

        res = nb.create_buffer_post(
            ch_id, svc, text, video_url=video_url, audio_id=audio_id, due_at=due_utc
        )
        if res.get("message"):
            results[svc] = f"errore: {res['message'][:120]}"
        else:
            results[svc] = f"OK ({due_lbl}{audio_note})"

    return results


def _publish_youtube_short(proposal: dict[str, Any]) -> str:
    import main as mc_main

    is_itphonk = "itphonk" in str(proposal.get("artist", "")).lower()
    youtube, channel_label = mc_main._get_youtube_service(is_itphonk)
    if youtube is None:
        return f"credenziali YouTube mancanti ({channel_label})"

    tz = smart_scheduler.resolve_timezone("Italian")
    sched_analysis = smart_scheduler.analyze_youtube_channel_schedule(youtube, tz=tz)
    existing_dt = sched_analysis.get("booked_datetimes") or sched_analysis.get("scheduled_datetimes") or []
    publish_at, publish_lbl = smart_scheduler.compute_best_schedule(
        platform="youtube",
        artist=proposal.get("artist", "spim ai project"),
        market="Italian",
        booked_datetimes_utc=existing_dt,
        min_gap_hours=24.0,
    )
    copies = proposal.get("copies") or {}
    yt_title = str(copies.get("yt_title") or proposal["title"])[:95]
    if "#shorts" not in yt_title.lower() and len(yt_title) <= 86:
        yt_title = f"{yt_title} #Shorts"
    yt_desc = str(copies.get("yt_description") or f"{proposal['title']} — {proposal.get('artist', '')}")

    with tempfile.TemporaryDirectory() as tmpdir:
        local_mp4 = Path(tmpdir) / Path(proposal["video_name"]).name
        subprocess.run(
            ["rclone", "copyto", proposal["video_remote_path"], str(local_mp4)],
            check=True,
            capture_output=True,
            text=True,
            timeout=90,
        )
        vid_id = mc_main._upload_single_video(
            youtube,
            str(local_mp4),
            yt_title,
            yt_desc,
            ["Shorts", proposal.get("artist", "spim ai project"), proposal["title"]],
            privacy="private",
            publish_at=publish_at,
            contains_ai=True,
            lang_code="it",
            notify_subscribers=False,
            enable_monetization=True,
        )
    return f"OK (https://youtube.com/shorts/{vid_id} • {publish_lbl})"


def apply_proposal(target_id: str, mode: str = "all") -> dict[str, Any]:
    proposals = load_json_safe(PROPOSALS_FILE, [])
    if not isinstance(proposals, list):
        raise RuntimeError("drive_social_proposals.json non valido.")

    prop = next((p for p in proposals if isinstance(p, dict) and p.get("id") == target_id), None)
    if not prop:
        raise ValueError(f"Proposta {target_id} non trovata.")

    if mode == "skip":
        prop["status"] = "skipped"
        atomic_write_json(PROPOSALS_FILE, proposals)
        _send_telegram(f"⏭️ <b>Saltato contenuto Drive:</b> {html.escape(prop['title'])}")
        return {"id": target_id, "status": "skipped"}

    eligible = set(prop.get("eligible_platforms") or [])
    if mode == "social":
        chosen = eligible & {"tiktok", "instagram"}
    elif mode == "ytshort":
        chosen = eligible & {"youtube_short"}
    else:
        chosen = set(eligible)

    outcomes: dict[str, str] = {}
    buf_targets = chosen & {"tiktok", "instagram"}
    if buf_targets:
        outcomes.update(_publish_on_buffer(prop, buf_targets))
    if "youtube_short" in chosen:
        try:
            outcomes["youtube_short"] = _publish_youtube_short(prop)
        except Exception as exc:
            outcomes["youtube_short"] = f"errore: {str(exc)[:140]}"

    history = load_json_safe(HISTORY_FILE, {})
    if not isinstance(history, dict):
        history = {}
    entry = history.setdefault(prop["dedup_key"], {"title": prop["title"], "published": {}})
    for plat, res_txt in outcomes.items():
        if res_txt.startswith("OK"):
            entry["published"][plat] = {
                "at": datetime.now(timezone.utc).isoformat(),
                "detail": res_txt,
            }
    atomic_write_json(HISTORY_FILE, history)

    any_ok = any(v.startswith("OK") for v in outcomes.values())
    prop["status"] = "applied" if any_ok else "error"
    if any_ok:
        prop["applied_at"] = datetime.now(timezone.utc).isoformat()
    prop["last_outcomes"] = outcomes
    atomic_write_json(PROPOSALS_FILE, proposals)

    lines = [
        f"📣 <b>Pubblicazione Drive completata:</b> {html.escape(prop['title'])}",
        f"🎤 <b>Canale:</b> {html.escape(prop.get('artist', ''))}",
    ]
    for plat, res_txt in outcomes.items():
        icon = "✅" if res_txt.startswith("OK") else "❌"
        lines.append(f"{icon} <b>{html.escape(plat)}:</b> {html.escape(res_txt)}")
    _send_telegram("\n".join(lines))
    return {"id": target_id, "status": prop["status"], "outcomes": outcomes}


def main() -> None:
    target_id = os.environ.get("TARGET_ID", "").strip()
    mode = os.environ.get("APPLY_MODE", "all").strip().lower() or "all"
    if not target_id:
        raise ValueError("TARGET_ID mancante.")
    apply_proposal(target_id, mode=mode)


if __name__ == "__main__":
    main()
