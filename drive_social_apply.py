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

import notion_client
import notify_buffer as nb
import smart_scheduler
from core_utils import atomic_write_json, load_json_safe, send_telegram_resilient
from state_paths import state_path

PROPOSALS_FILE = state_path("drive_social_proposals.json")
HISTORY_FILE = state_path("drive_social_history.json")


ALLOWED_DRIVE_HOSTS = {"drive.google.com", "drive.usercontent.google.com"}


def _normalize_drive_download_url(drive_id_or_url: str) -> str:
    import re as _re
    from urllib.parse import urlparse, parse_qs

    v = str(drive_id_or_url or "").strip()
    if not v:
        return ""

    # URL: accetta solo host Drive allowlist
    if v.startswith("http://") or v.startswith("https://"):
        try:
            parsed = urlparse(v)
        except Exception:
            return ""
        host = (parsed.hostname or "").lower()
        if host not in ALLOWED_DRIVE_HOSTS:
            return ""
        # /file/d/<id>
        m2 = _re.search(r"/file/d/([A-Za-z0-9_-]+)", parsed.path or "")
        if m2:
            v = m2.group(1)
        else:
            qid = (parse_qs(parsed.query or "").get("id") or [""])[0]
            if qid:
                v = qid
            else:
                return ""
    else:
        # ID grezzo
        m = _re.fullmatch(r"[A-Za-z0-9_-]{10,}", v)
        if not m:
            return ""

    if not _re.fullmatch(r"[A-Za-z0-9_-]{10,}", v):
        return ""
    return f"https://drive.usercontent.google.com/download?id={v}&export=download&confirm=t"


def _is_allowed_drive_url(url: str) -> bool:
    """True solo per URL https canoniche verso gli host Drive in allowlist.

    Il netloc deve coincidere con l'host (eventualmente con :443): cosi' una
    URL come ``https://evil.com\\@drive.usercontent.google.com/x`` viene
    rifiutata anche se ``urlparse`` ne legge l'hostname come Drive. Requests
    la interpreterebbe invece come evil.com (differenza di parsing).
    """
    from urllib.parse import urlparse

    raw = str(url or "")
    if not raw or any(ch in raw for ch in "\\\r\n\t") or any(ord(ch) < 32 for ch in raw):
        return False
    try:
        parsed = urlparse(raw)
        port = parsed.port
    except Exception:
        return False
    if parsed.scheme != "https":
        return False
    if parsed.username or parsed.password:
        return False
    if port not in (None, 443):
        return False
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_DRIVE_HOSTS:
        return False
    return (parsed.netloc or "").lower() in {host, f"{host}:443"}


def _verify_drive_link(url: str, timeout_s: int = 20) -> tuple[bool, str]:
    """Verifica che il link Drive sia raggiungibile senza seguire redirect fuori allowlist."""
    import requests
    if not _is_allowed_drive_url(url):
        return False, "host Drive non consentito"
    try:
        r = requests.head(url, allow_redirects=False, timeout=timeout_s)
        # consenti solo redirect verso host Drive allowlist (se presenti)
        if 300 <= r.status_code < 400:
            loc = str(r.headers.get("Location") or "")
            try:
                r.close()
            except Exception:
                pass
            if not loc:
                return False, f"HTTP {r.status_code} redirect senza Location"
            # normalizza/valida redirect target
            if loc.startswith("/"):
                loc = "https://drive.usercontent.google.com" + loc
            if not _is_allowed_drive_url(loc):
                return False, "redirect fuori allowlist"
            r = requests.get(loc, allow_redirects=False, timeout=timeout_s, stream=True)
        if r.status_code >= 400:
            try:
                r.close()
            except Exception:
                pass
            r = requests.get(url, allow_redirects=False, timeout=timeout_s, stream=True)
        ok = r.status_code < 400
        status = r.status_code
        try:
            r.close()
        except Exception:
            pass
        return ok, f"HTTP {status}"
    except Exception as e:
        return False, str(e)[:120]


def _ensure_public_drive_url(remote_path: str, drive_id: str) -> str:
    # 1) Se abbiamo gi? un id/link diretto, normalizzalo.
    direct = _normalize_drive_download_url(drive_id)
    if direct:
        return direct
    # 2) Prova a ottenere un link da rclone e normalizzalo.
    try:
        res = subprocess.run(["rclone", "link", remote_path], check=False, capture_output=True, text=True, timeout=20)
        candidate = (res.stdout or "").strip().splitlines()[-1].strip() if (res.stdout or "").strip() else ""
        direct = _normalize_drive_download_url(candidate)
        if direct:
            return direct
    except Exception as exc:
        print(f"?? Errore rclone link (drive_social_apply): {exc}")
    return _normalize_drive_download_url(drive_id)


def _publish_on_buffer(proposal: dict[str, Any], target_services: set[str]) -> dict[str, str]:
    is_itphonk = "itphonk" in str(proposal.get("artist", "")).lower()
    token = (
        os.environ.get("BUFFER_API_ITPHONK", "").strip()
        if is_itphonk
        else os.environ.get("BUFFER_API_TOKEN", "").strip()
    )
    if not token:
        return {s: "token Buffer mancante" for s in target_services}

    with nb.use_buffer_token(token):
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


def _publish_youtube_full(proposal: dict[str, Any]) -> str:
    """Pubblica un video YouTube completo (16:9), senza tag Shorts."""
    import main as mc_main

    remote_path = str(
        proposal.get("youtube_video_remote_path") or proposal.get("video_remote_path") or ""
    )
    video_name = str(proposal.get("youtube_video_name") or proposal.get("video_name") or "")
    if not remote_path or not video_name:
        return "errore: video YouTube non disponibile"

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
    yt_desc = str(copies.get("yt_description") or f"{proposal['title']} — {proposal.get('artist', '')}")

    with tempfile.TemporaryDirectory() as tmpdir:
        local_mp4 = Path(tmpdir) / Path(video_name).name
        subprocess.run(
            ["rclone", "copyto", remote_path, str(local_mp4)],
            check=True,
            capture_output=True,
            text=True,
            timeout=180,
        )
        vid_id = mc_main._upload_single_video(
            youtube,
            str(local_mp4),
            yt_title,
            yt_desc,
            [proposal.get("artist", "spim ai project"), proposal["title"]],
            privacy="private",
            publish_at=publish_at,
            contains_ai=True,
            lang_code="it",
            notify_subscribers=False,
            enable_monetization=True,
        )
    return f"OK (https://youtube.com/watch?v={vid_id} • {publish_lbl})"


def is_translation_video(proposal: dict[str, Any]) -> bool:
    """True se la proposta e' un video di traduzione/adattamento."""
    if proposal.get("is_translation"):
        return True
    blob = " ".join(
        str(proposal.get(k) or "")
        for k in ("folder", "title", "artist", "video_name", "youtube_video_name")
    ).lower()
    return any(marker in blob for marker in ("traduz", "translat", "adattamento"))


def run_drive_social_apply(
    *,
    prioritize_translations: bool = True,
    include_youtube: bool = True,
) -> str:
    """Pubblica le proposte Drive in attesa, con le traduzioni in testa."""
    proposals = load_json_safe(PROPOSALS_FILE, [])
    if not isinstance(proposals, list):
        raise RuntimeError("drive_social_proposals.json non valido.")

    pending = [
        p for p in proposals
        if isinstance(p, dict) and str(p.get("status") or "") in ("pending", "partial")
    ]
    if prioritize_translations:
        pending.sort(key=lambda p: not is_translation_video(p))

    published = 0
    skipped = 0
    errors: list[str] = []
    for prop in pending:
        eligible = set(prop.get("eligible_platforms") or [])
        if not include_youtube:
            eligible -= {"youtube", "youtube_short"}
            if not eligible:
                skipped += 1
                continue
            mode = "social"
        else:
            mode = "all"
        try:
            result = apply_proposal(str(prop["id"]), mode=mode)
            if result.get("status") == "applied":
                published += 1
            else:
                errors.append(str(prop.get("id")))
        except Exception as exc:
            errors.append(f"{prop.get('id')}: {exc}")

    msg = (
        f"📣 <b>Pubblicazione Drive completata:</b> {published} pubblicati"
        f" • {skipped} saltati • {len(errors)} errori."
    )
    if errors:
        msg += "\n" + "\n".join(f"❌ <code>{html.escape(e[:160])}</code>" for e in errors[:5])
    return msg


def apply_proposal(target_id: str, mode: str = "all") -> dict[str, Any]:
    proposals = load_json_safe(PROPOSALS_FILE, [])
    if not isinstance(proposals, list):
        raise RuntimeError("drive_social_proposals.json non valido.")

    prop = next((p for p in proposals if isinstance(p, dict) and p.get("id") == target_id), None)
    if not prop:
        raise ValueError(f"Proposta {target_id} non trovata.")

    if mode == "skip":
        prop["status"] = "skipped"
        notion_meta = notion_client.sync_proposal(prop, publish_status="Bozza")
        if notion_meta:
            prop.update(notion_meta)
        atomic_write_json(PROPOSALS_FILE, proposals)
        send_telegram_resilient(
            f"⏭️ <b>Saltato contenuto Drive:</b> {html.escape(prop['title'])}",
            log_prefix="DriveSocialApply",
        )
        return {"id": target_id, "status": "skipped"}

    # I metadati editoriali possono arrivare da Notion (Notion vince sul repo).
    prop.update(notion_client.apply_editorial_overrides(prop))

    eligible = set(prop.get("eligible_platforms") or [])
    if mode == "social":
        chosen = eligible & {"tiktok", "instagram"}
    elif mode == "ytshort":
        chosen = eligible & {"youtube_short"}
    elif mode == "youtube":
        chosen = eligible & {"youtube"}
    else:
        chosen = set(eligible)

    # Su retry parziale, salta le piattaforme gia pubblicate con successo.
    prev_outcomes = prop.get("last_outcomes") if isinstance(prop.get("last_outcomes"), dict) else {}
    already_ok = {k for k, v in prev_outcomes.items() if str(v).startswith("OK")}
    to_publish = {p for p in chosen if p not in already_ok}

    outcomes: dict[str, str] = dict(prev_outcomes)
    if to_publish:
        drive_id_raw = (
            prop.get("video_drive_id")
            or prop.get("drive_id")
            or ""
        )
        yt_drive_id_raw = prop.get("youtube_video_drive_id") or ""
        # per target solo YouTube/YTShort preferisci l'id video YouTube dedicato se presente
        if to_publish.issubset({"youtube", "youtube_short"}) and yt_drive_id_raw:
            drive_id_raw = yt_drive_id_raw or drive_id_raw
        drive_link = (
            _normalize_drive_download_url(str(prop.get("drive_direct_url") or ""))
            or _normalize_drive_download_url(drive_id_raw)
            or ""
        ).strip()
        ok_link, link_info = _verify_drive_link(drive_link) if drive_link else (False, "link Drive mancante")
        if not ok_link:
            for plat in sorted(to_publish):
                outcomes[plat] = f"errore: link Drive non verificato ({link_info})"
        else:
            buf_targets = to_publish & {"tiktok", "instagram"}
            if buf_targets:
                outcomes.update(_publish_on_buffer(prop, buf_targets))
            if "youtube" in to_publish:
                try:
                    outcomes["youtube"] = _publish_youtube_full(prop)
                except Exception as exc:
                    outcomes["youtube"] = f"errore: {str(exc)[:140]}"
            if "youtube_short" in to_publish:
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

    chosen_outcomes = {k: v for k, v in outcomes.items() if k in chosen}
    any_ok = any(str(v).startswith("OK") for v in chosen_outcomes.values())
    any_fail = any(not str(v).startswith("OK") for v in chosen_outcomes.values())
    if any_ok and any_fail:
        prop["status"] = "partial"
    elif any_ok:
        prop["status"] = "applied"
    else:
        prop["status"] = "error"
    if any_ok:
        prop["applied_at"] = datetime.now(timezone.utc).isoformat()
    prop["last_outcomes"] = outcomes
    notion_meta = notion_client.sync_proposal(prop, outcomes=chosen_outcomes)
    if notion_meta:
        prop.update(notion_meta)
    atomic_write_json(PROPOSALS_FILE, proposals)

    lines = [
        f"📣 <b>Pubblicazione Drive completata:</b> {html.escape(prop['title'])}",
        f"🎤 <b>Canale:</b> {html.escape(prop.get('artist', ''))}",
    ]
    for plat, res_txt in outcomes.items():
        icon = "✅" if res_txt.startswith("OK") else "❌"
        lines.append(f"{icon} <b>{html.escape(plat)}:</b> {html.escape(res_txt)}")
    send_telegram_resilient("\n".join(lines), log_prefix="DriveSocialApply")
    return {"id": target_id, "status": prop["status"], "outcomes": outcomes}


def main() -> None:
    target_id = os.environ.get("TARGET_ID", "").strip()
    mode = os.environ.get("APPLY_MODE", "all").strip().lower() or "all"
    if not target_id:
        raise ValueError("TARGET_ID mancante.")
    apply_proposal(target_id, mode=mode)


if __name__ == "__main__":
    main()
