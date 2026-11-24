import html
import os
from datetime import datetime, timezone

from googleapiclient.http import MediaFileUpload

from yt_audit_common import (
    HISTORY_FILE,
    PROPOSALS_FILE,
    get_youtube_service,
    load_json,
    sanitize_description,
    sanitize_tags,
    sanitize_title,
    save_json,
    tg_post_safe,
)

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
TARGET_ID = os.environ.get("TARGET_ID", "").strip()
APPLY_MODE = os.environ.get("APPLY_MODE", "all").strip()
AUTO_POST_COMMENT = os.environ.get("AUTO_POST_COMMENT", "0").strip() == "1"



def _maybe_post_pinned_comment(yt, video_id: str, comment_text: str):
    """Se AUTO_POST_COMMENT=1, pubblica il commento suggerito sul video YouTube."""
    text = (comment_text or "").strip()
    if not AUTO_POST_COMMENT or not text:
        return False
    try:
        yt.commentThreads().insert(
            part="snippet",
            body={
                "snippet": {
                    "videoId": video_id,
                    "topLevelComment": {
                        "snippet": {
                            "textOriginal": text[:500],
                        }
                    },
                }
            },
        ).execute()
        return True
    except Exception as e:
        print(f"[!] Impossibile pubblicare commento su {video_id}: {e}")
        return False


def apply_single(p, mode):
    yt = get_youtube_service(p["channel"])
    if not yt:
        raise RuntimeError(f"Credenziali YouTube mancanti per {p['channel']}.")

    video_id = p["video_id"]
    new = p["proposed"]
    applied_parts = []

    if mode in ("all", "meta"):
        cur_resp = yt.videos().list(part="snippet,status", id=video_id).execute()
        items = cur_resp.get("items", [])
        if not items:
            raise RuntimeError(f"Video {video_id} non trovato.")
        snippet = items[0]["snippet"]
        status = items[0]["status"]

        snippet["title"] = sanitize_title(new["new_title"])
        snippet["description"] = sanitize_description(
            new["new_description"],
            original_description=snippet.get("description", ""),
        )
        snippet["tags"] = sanitize_tags(new.get("new_tags", []))
        snippet["categoryId"] = str(new.get("category_id") or "10")
        if new.get("default_language"):
            snippet["defaultLanguage"] = new["default_language"]
        if new.get("default_audio_language"):
            snippet["defaultAudioLanguage"] = new["default_audio_language"]

        status_body = {
            "privacyStatus": status.get("privacyStatus", "public"),
            "selfDeclaredMadeForKids": False,
            "embeddable": True,
        }
        yt.videos().update(
            part="snippet,status",
            body={"id": video_id, "snippet": snippet, "status": status_body},
        ).execute()
        applied_parts.append("SEO+Config")

    thumb_path = p.get("preview_thumb_path")
    if mode in ("all", "thumb"):
        if thumb_path and os.path.exists(thumb_path):
            media = MediaFileUpload(thumb_path, mimetype="image/jpeg")
            yt.thumbnails().set(videoId=video_id, media_body=media).execute()
            applied_parts.append("Copertina")
        elif mode == "thumb":
            raise FileNotFoundError(f"Anteprima copertina non trovata: {thumb_path}")

    if not applied_parts:
        raise RuntimeError(f"Nessuna modifica applicata per mode={mode}.")

    if thumb_path and os.path.exists(thumb_path):
        os.remove(thumb_path)
    p["preview_thumb_path"] = None

    if mode in ("all", "meta"):
        _maybe_post_pinned_comment(yt, video_id, new.get("pinned_comment", ""))

    return applied_parts


def main():
    proposals = load_json(PROPOSALS_FILE, [])
    history = load_json(HISTORY_FILE, [])

    if APPLY_MODE == "batch_all":
        targets = [p for p in proposals if p.get("batch_id") == TARGET_ID and p.get("status") == "approved_batch"]
        effective_mode = "all"
    elif APPLY_MODE == "batch_meta":
        targets = [p for p in proposals if p.get("batch_id") == TARGET_ID and p.get("status") == "approved_batch_meta"]
        effective_mode = "meta"
    else:
        targets = [p for p in proposals if p.get("id") == TARGET_ID]
        effective_mode = APPLY_MODE

    results = []
    for p in targets:
        try:
            parts = apply_single(p, effective_mode)
            p["status"] = f"applied_{effective_mode}"
            history.append({
                "proposal_id": p["id"],
                "channel": p["channel"],
                "video_id": p["video_id"],
                "applied_mode": effective_mode,
                "applied_parts": parts,
                "prompt_version": p.get("prompt_version", 1),
                "applied_at": datetime.now(timezone.utc).isoformat(),
                "views_before": p["current"]["views"],
                "views_per_day_before": p["current"]["views_per_day"],
                "evaluated": False,
            })
            pin_txt = (p.get("proposed") or {}).get("pinned_comment", "").strip()
            line = f"✅ https://youtu.be/{p['video_id']} ({' + '.join(parts)})"
            if pin_txt and effective_mode in ("all", "meta"):
                line += f"\n   💬 <i>Commento da fissare:</i> <code>{html.escape(pin_txt[:180])}</code>"
            results.append(line)
        except Exception as e:
            p["status"] = "error"
            results.append(f"❌ {p['video_id']}: {html.escape(str(e)[:150])}")

    save_json(PROPOSALS_FILE, proposals)
    save_json(HISTORY_FILE, history)

    if results:
        tg_post_safe(
            TELEGRAM_TOKEN,
            "sendMessage",
            payload={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": "🛠️ <b>Ottimizzazioni YouTube applicate:</b>\n" + "\n".join(results),
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
        )


if __name__ == "__main__":
    main()
