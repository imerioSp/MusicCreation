import html
import os
from datetime import datetime, timezone

import yt_audit_common as yac
from state_paths import state_path

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
PROPOSAL_ID = os.environ.get("PROPOSAL_ID", "").strip()
SCHEDULE_PROPOSALS_FILE = state_path("yt_schedule_proposals.json")


def apply_schedule_proposal(proposal: dict) -> dict:
    youtube = yac.get_youtube_service(proposal["channel"])
    if not youtube:
        raise RuntimeError(f"Credenziali YouTube mancanti per {proposal['channel']}")

    scheduled = []
    skipped = []
    errors = []

    for item in proposal.get("items") or []:
        vid = item["video_id"]
        target_iso = item["proposed_publish_at"]
        try:
            cur_resp = youtube.videos().list(part="status", id=vid).execute()
            v_items = cur_resp.get("items", [])
            if not v_items:
                errors.append(f"{vid}: video non trovato")
                continue

            st = dict(v_items[0].get("status") or {})
            if str(st.get("privacyStatus") or "").lower() != "private":
                skipped.append(f"{vid} (già {st.get('privacyStatus')})")
                continue

            status_body = {
                "privacyStatus": "private",
                "publishAt": target_iso,
                "selfDeclaredMadeForKids": bool(st.get("selfDeclaredMadeForKids", False)),
                "embeddable": bool(st.get("embeddable", True)),
            }
            if "containsSyntheticMedia" in st:
                status_body["containsSyntheticMedia"] = bool(st["containsSyntheticMedia"])

            youtube.videos().update(
                part="status",
                body={"id": vid, "status": status_body},
            ).execute()
            scheduled.append(item)
            print(f"-> Programmato {vid} per {item.get('proposed_label', target_iso)}")
        except Exception as e:
            errors.append(f"{vid}: {str(e)[:120]}")
            print(f"[!] Errore programmazione {vid}: {e}")

    return {"scheduled": scheduled, "skipped": skipped, "errors": errors}


def apply_proposal_by_id(proposal_id: str) -> dict | None:
    """Applica la proposta di programmazione con l'id indicato.

    API Python esplicita: non legge (né muta) ``os.environ['PROPOSAL_ID']``.
    Ritorna il risultato dell'applicazione, o ``None`` se la proposta era
    già stata applicata in precedenza.
    """
    pid = str(proposal_id or "").strip()
    if not pid:
        raise ValueError("PROPOSAL_ID mancante.")

    proposals = yac.load_json(SCHEDULE_PROPOSALS_FILE, [])
    target = next((p for p in proposals if isinstance(p, dict) and p.get("id") == pid), None)
    if not target:
        raise ValueError(f"Proposta programmazione {pid} non trovata.")

    if target.get("status") in ("applied", "applied_with_errors"):
        print(f"Proposta {pid} già applicata.")
        return None
    if target.get("status") in ("ignored", "rejected", "superseded", "expired"):
        raise ValueError(f"Proposta {pid} chiusa ({target.get('status')}), applicazione annullata.")

    res = apply_schedule_proposal(target)
    target["status"] = "applied" if not res["errors"] else "applied_with_errors"
    target["applied_at"] = datetime.now(timezone.utc).isoformat()
    yac.save_json(SCHEDULE_PROPOSALS_FILE, proposals)

    _notify_schedule_result(target, res)
    return res


def main(proposal_id: str | None = None):
    """Entrypoint CLI/workflow: risolve l'id da argomento o da ``PROPOSAL_ID``."""
    apply_proposal_by_id(proposal_id or PROPOSAL_ID)


def _notify_schedule_result(target: dict, res: dict):
    artist = target.get("artist") or ("ItPhonk" if target.get("channel") == "itphonk" else "spim ai project")
    lines = [
        f"✅ <b>Programmazione YouTube applicata ({html.escape(artist)})</b>",
        f"• ⏰ Video programmati: <b>{len(res['scheduled'])}</b> (distanza ≥ 24h)",
    ]
    for it in res["scheduled"][:15]:
        vid = html.escape(str(it["video_id"]))
        title = html.escape(str(it.get("title", vid))[:50])
        lines.append(f'• <a href="https://youtu.be/{vid}">{title}</a> → <b>{html.escape(it.get("proposed_label", it["proposed_publish_at"]))}</b>')
    if res["skipped"]:
        lines.append(f"• ⏭️ Saltati: <code>{html.escape(', '.join(res['skipped'][:5]))}</code>")
    if res["errors"]:
        lines.append(f"• ⚠️ Errori ({len(res['errors'])}): <code>{html.escape(res['errors'][0][:160])}</code>")

    if TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
        yac.tg_post_safe(
            TELEGRAM_TOKEN,
            "sendMessage",
            payload={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": "\n".join(lines)[:3900],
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
                    "text": f"❌ <b>Errore apply programmazione ({html.escape(PROPOSAL_ID)}):</b>\n<code>{html.escape(str(err)[:240])}</code>",
                    "parse_mode": "HTML",
                },
            )
        raise
