"""Applica le modifiche approvate alle playlist YouTube."""

import channels
import html
import os
from datetime import datetime, timezone

import yt_audit_common as yac
from state_paths import state_path

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
PROPOSAL_ID = os.environ.get("PROPOSAL_ID", "").strip()
PLAYLIST_PROPOSALS_FILE = state_path("yt_playlist_proposals.json")


def apply_playlist_proposal(proposal: dict) -> dict:
    youtube = yac.get_youtube_service(proposal["channel"])
    if not youtube:
        raise RuntimeError(f"Credenziali YouTube mancanti per {proposal['channel']}")

    plan = proposal.get("plan", {})
    created_links = []
    added_count = 0
    removed_count = 0
    errors = []

    # 1) Crea nuove playlist e inserisce i video
    for np in plan.get("new_playlists", []):
        try:
            pl_resp = youtube.playlists().insert(
                part="snippet,status",
                body={
                    "snippet": {
                        "title": yac.sanitize_title(np["title"]),
                        "description": yac.sanitize_description(np.get("description", "")),
                    },
                    "status": {"privacyStatus": "public"},
                },
            ).execute()
            new_pl_id = pl_resp["id"]
            created_links.append((np["title"], f"https://www.youtube.com/playlist?list={new_pl_id}"))

            for vid in dict.fromkeys(np.get("video_ids", [])):
                try:
                    youtube.playlistItems().insert(
                        part="snippet",
                        body={
                            "snippet": {
                                "playlistId": new_pl_id,
                                "resourceId": {"kind": "youtube#video", "videoId": vid},
                            }
                        },
                    ).execute()
                    added_count += 1
                except Exception as e:
                    errors.append(f"add {vid} -> {np['title']}: {e}")
        except Exception as e:
            errors.append(f"create '{np.get('title')}': {e}")

    # 2) Aggiunge video alle playlist esistenti
    for add in plan.get("add_to_existing", []):
        pl_id = add["playlist_id"]
        for vid in dict.fromkeys(add.get("video_ids", [])):
            try:
                youtube.playlistItems().insert(
                    part="snippet",
                    body={
                        "snippet": {
                            "playlistId": pl_id,
                            "resourceId": {"kind": "youtube#video", "videoId": vid},
                        }
                    },
                ).execute()
                added_count += 1
            except Exception as e:
                errors.append(f"add {vid} -> {add.get('playlist_title', pl_id)}: {e}")

    # 3) Rimuove video dalle playlist esistenti
    for rem in plan.get("remove_from_existing", []):
        item_id = rem.get("playlist_item_id")
        if not item_id:
            continue
        try:
            youtube.playlistItems().delete(id=item_id).execute()
            removed_count += 1
        except Exception as e:
            errors.append(f"remove {rem.get('video_id')} da {rem.get('playlist_title', '')}: {e}")

    return {
        "created_links": created_links,
        "added_count": added_count,
        "removed_count": removed_count,
        "errors": errors,
    }


def main():
    if not PROPOSAL_ID:
        raise ValueError("PROPOSAL_ID mancante.")

    proposals = yac.load_json(PLAYLIST_PROPOSALS_FILE, [])
    target = next((p for p in proposals if p.get("id") == PROPOSAL_ID), None)
    if not target:
        raise ValueError(f"Proposta playlist {PROPOSAL_ID} non trovata.")

    if target.get("status") in ("applied", "applied_with_errors"):
        print(f"Proposta {PROPOSAL_ID} gia applicata.")
        return
    if target.get("status") in ("ignored", "rejected", "expired"):
        raise ValueError(f"Proposta {PROPOSAL_ID} chiusa ({target.get('status')}), applicazione annullata.")

    res = apply_playlist_proposal(target)
    target["status"] = "applied" if not res["errors"] else "applied_with_errors"
    target["applied_at"] = datetime.now(timezone.utc).isoformat()
    yac.save_json(PLAYLIST_PROPOSALS_FILE, proposals)

    ch_label = channels.B() if channels.is_b(target["channel"]) else channels.A()
    lines = [
        f"✅ <b>Playlist YouTube aggiornate ({html.escape(ch_label)})</b>\n",
        f"• ➕ Nuove playlist create: <b>{len(res['created_links'])}</b>",
        f"• 📥 Video aggiunti: <b>{res['added_count']}</b>",
        f"• 🗑️ Video rimossi: <b>{res['removed_count']}</b>",
    ]
    if res["created_links"]:
        lines.append("\n<b>Link nuove playlist:</b>")
        for title, url in res["created_links"]:
            lines.append(f'• <a href="{html.escape(url, quote=True)}">{html.escape(title)}</a>')
    if res["errors"]:
        lines.append(f"\n⚠️ Avvisi ({len(res['errors'])}): <code>{html.escape(res['errors'][0][:180])}</code>")

    if TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
        yac.tg_post_safe(
            TELEGRAM_TOKEN,
            "sendMessage",
            payload={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": "\n".join(lines),
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
        )


if __name__ == "__main__":
    try:
        main()
    except Exception as err:
        if TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
            yac.tg_post_safe(
                TELEGRAM_TOKEN,
                "sendMessage",
                payload={
                    "chat_id": TELEGRAM_CHAT_ID,
                    "text": f"❌ <b>Errore apply playlist ({html.escape(PROPOSAL_ID)}):</b>\n<code>{html.escape(str(err)[:240])}</code>",
                    "parse_mode": "HTML",
                },
            )
        raise
