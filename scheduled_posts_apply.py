"""
Applica la riprogrammazione approvata su Telegram per un singolo post/video
presente in `scheduled_posts_queue.json` (Instagram/TikTok via Buffer o YouTube via Data API).
0 token AI consumati.
"""
from __future__ import annotations

import html
import os
from datetime import datetime, timezone
from typing import Any

import requests

import notify_buffer as nb
import yt_audit_common as yac
from core_utils import atomic_write_json, load_json_safe
from state_paths import state_path

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
QUEUE_FILE = state_path("scheduled_posts_queue.json")


def _send_telegram(text: str) -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": text[:3900],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=15,
        )
        if not r.ok:
            requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                json={"chat_id": TELEGRAM_CHAT_ID, "text": text[:3900], "disable_web_page_preview": True},
                timeout=15,
            )
    except Exception as exc:
        print(f"[ScheduledApply] Errore invio Telegram: {exc}")


def reschedule_buffer_post(channel_key: str, post_id: str, new_due_iso: str) -> tuple[bool, str]:
    token = (
        os.environ.get("BUFFER_API_ITPHONK", "").strip()
        if channel_key == "itphonk"
        else os.environ.get("BUFFER_API_TOKEN", "").strip()
    )
    if not token:
        return False, f"Token Buffer mancante per {channel_key}"

    nb.BUFFER_API_TOKEN = token
    last_err = "risposta updatePost vuota"
    for input_type, field in (("EditPostInput", "editPost"), ("UpdatePostInput", "updatePost")):
        mutation = f"""
        mutation ReschedulePost($input: {input_type}!) {{
          {field}(input: $input) {{
            ... on PostActionSuccess {{
              post {{
                id
                dueAt
              }}
            }}
            ... on MutationError {{
              message
            }}
          }}
        }}
        """
        try:
            res = nb.buffer_graphql(
                mutation,
                {"input": {"id": post_id, "dueAt": new_due_iso}},
                retries=2,
            )
        except Exception as exc:
            last_err = str(exc)[:160]
            continue
        upd = res.get(field) or {}
        if upd.get("message"):
            last_err = str(upd["message"])[:160]
            continue
        if upd.get("post"):
            return True, new_due_iso
    return False, last_err


def reschedule_youtube_video(channel_key: str, video_id: str, new_publish_iso: str) -> tuple[bool, str]:
    yt = yac.get_youtube_service(channel_key)
    if not yt:
        return False, f"Credenziali YouTube mancanti per {channel_key}"

    try:
        v_resp = yt.videos().list(part="status", id=video_id).execute()
        items = v_resp.get("items") or []
        if not items:
            return False, f"Video {video_id} non trovato su YouTube"
        cur_status = items[0].get("status") or {}
        if str(cur_status.get("privacyStatus") or "").lower() != "private":
            return False, f"Video {video_id} non è più privato (stato: {cur_status.get('privacyStatus')})"

        new_status: dict[str, Any] = {
            "privacyStatus": "private",
            "publishAt": new_publish_iso,
            "selfDeclaredMadeForKids": bool(cur_status.get("selfDeclaredMadeForKids", False)),
            "embeddable": bool(cur_status.get("embeddable", True)),
        }
        if "containsSyntheticMedia" in cur_status:
            new_status["containsSyntheticMedia"] = bool(cur_status["containsSyntheticMedia"])
        if cur_status.get("license"):
            new_status["license"] = cur_status["license"]
        if "publicStatsViewable" in cur_status:
            new_status["publicStatsViewable"] = bool(cur_status["publicStatsViewable"])

        try:
            yt.videos().update(part="status", body={"id": video_id, "status": new_status}).execute()
        except Exception as first_exc:
            if "containsSyntheticMedia" in new_status and "400" in str(first_exc):
                new_status.pop("containsSyntheticMedia", None)
                yt.videos().update(part="status", body={"id": video_id, "status": new_status}).execute()
            else:
                raise
        return True, new_publish_iso
    except Exception as exc:
        return False, str(exc)[:180]


def apply_reschedule(item_id: str, queue_file: str = QUEUE_FILE) -> dict[str, Any]:
    queue = load_json_safe(queue_file, [])
    if not isinstance(queue, list):
        raise RuntimeError("scheduled_posts_queue.json non valido.")

    item = next((x for x in queue if isinstance(x, dict) and x.get("id") == item_id), None)
    if not item:
        raise ValueError(f"Elemento {item_id} non trovato in {queue_file}.")

    plat = str(item.get("platform") or "").lower()
    ch_key = str(item.get("channel") or "spim")
    target_id = str(item.get("target_id") or "")
    new_iso = str(item.get("proposed_at") or "")

    if plat in ("instagram", "tiktok"):
        ok, detail = reschedule_buffer_post(ch_key, target_id, new_iso)
    elif plat.startswith("youtube"):
        ok, detail = reschedule_youtube_video(ch_key, target_id, new_iso)
    else:
        ok, detail = False, f"Piattaforma non supportata: {plat}"

    now_iso = datetime.now(timezone.utc).isoformat()
    if ok:
        item["status"] = "rescheduled"
        item["previous_at"] = item.get("current_at", "")
        item["current_at"] = new_iso
        item["applied_at"] = now_iso
        msg = (
            f"✅ <b>Riprogrammazione completata!</b>\n"
            f"📡 <b>Piattaforma:</b> {html.escape(plat)} ({html.escape(str(item.get('artist', ch_key)))})\n"
            f"📝 {html.escape(str(item.get('title', '')))}\n"
            f"⏰ <code>{html.escape(str(item.get('current_label', '')))}</code> → <b><code>{html.escape(str(item.get('proposed_label', new_iso)))}</code></b>"
        )
    else:
        item["status"] = "error"
        item["last_error"] = detail
        msg = (
            f"❌ <b>Riprogrammazione fallita</b> ({html.escape(plat)} — {html.escape(str(item.get('artist', ch_key)))})\n"
            f"📝 {html.escape(str(item.get('title', '')))}\n"
            f"⚠️ <code>{html.escape(detail)}</code>"
        )

    atomic_write_json(queue_file, queue)
    _send_telegram(msg)
    return {"id": item_id, "ok": ok, "detail": detail}


def main() -> None:
    item_id = os.environ.get("ITEM_ID", "").strip()
    if not item_id:
        raise ValueError("ITEM_ID mancante.")
    res = apply_reschedule(item_id)
    if not res["ok"]:
        raise RuntimeError(f"Riprogrammazione fallita per {item_id}: {res['detail']}")


if __name__ == "__main__":
    main()
