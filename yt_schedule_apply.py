"""Applica le modifiche approvate alla schedulazione YouTube."""

import channels
import html
import os
from datetime import UTC, datetime

import smart_scheduler
import yt_audit_common as yac
from state_paths import state_path
from yt_schedule_audit import MIN_GAP_HOURS, _ensure_min_gap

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
    now_utc = datetime.now(UTC)
    min_gap_hours = float(proposal.get("min_gap_hours") or MIN_GAP_HOURS)

    # Gap minimo: riusa la stessa logica dell'audit; gli slot gi? applicati in questo batch contano.
    booked: list[datetime] = []

    for item in proposal.get("items") or []:
        vid = item["video_id"]
        target_iso = str(item.get("proposed_publish_at") or "").strip()
        try:
            target_dt = smart_scheduler.parse_utc_iso(target_iso)
            if not target_dt or target_dt <= now_utc:
                errors.append(f"{vid}: orario non valido o nel passato ({target_iso})")
                continue

            # Applica la stessa logica di gap dell'audit.
            target_dt, target_iso, target_label = _ensure_min_gap(
                target_dt,
                booked,
                smart_scheduler.resolve_timezone(proposal.get("market") or "Italian"),
                min_gap_hours=min_gap_hours,
            )
            item["proposed_publish_at"] = target_iso
            item["proposed_label"] = target_label

            cur_resp = youtube.videos().list(part="status", id=vid).execute()
            v_items = cur_resp.get("items", [])
            if not v_items:
                errors.append(f"{vid}: video non trovato")
                continue

            st = dict(v_items[0].get("status") or {})
            if str(st.get("privacyStatus") or "").lower() != "private":
                skipped.append(f"{vid} (gi? {st.get('privacyStatus')})")
                continue

            status_body = dict(st)
            for _k in ("uploadStatus", "failureReason", "rejectionReason"):
                status_body.pop(_k, None)
            status_body["privacyStatus"] = "private"
            status_body["publishAt"] = target_iso

            youtube.videos().update(
                part="status",
                body={"id": vid, "status": status_body},
            ).execute()
            booked.append(target_dt)
            scheduled.append(item)
            print(f"-> Programmato {vid} per {item.get('proposed_label', target_iso)}")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{vid}: {str(e)[:120]}")
            print(f"[!] Errore programmazione {vid}: {e}")

    return {"scheduled": scheduled, "skipped": skipped, "errors": errors}


def main():
    if not PROPOSAL_ID:
        raise ValueError("PROPOSAL_ID mancante.")

    proposals = yac.load_json(SCHEDULE_PROPOSALS_FILE, [])
    target = next((p for p in proposals if isinstance(p, dict) and p.get("id") == PROPOSAL_ID), None)
    if not target:
        raise ValueError(f"Proposta programmazione {PROPOSAL_ID} non trovata.")

    if target.get("status") in ("applied", "applied_with_errors"):
        print(f"Proposta {PROPOSAL_ID} gi? applicata.")
        return
    if target.get("status") in ("ignored", "rejected", "superseded", "expired"):
        raise ValueError(f"Proposta {PROPOSAL_ID} chiusa ({target.get('status')}), applicazione annullata.")

    res = apply_schedule_proposal(target)
    target["status"] = "applied" if not res["errors"] else "applied_with_errors"
    target["applied_at"] = datetime.now(UTC).isoformat()
    yac.save_json(SCHEDULE_PROPOSALS_FILE, proposals)

    artist = target.get("artist") or (channels.B() if channels.is_b(target.get("channel")) else channels.A())
    gap_h = int(float(target.get("min_gap_hours") or MIN_GAP_HOURS))
    lines = [
        f"? <b>Programmazione YouTube applicata ({html.escape(artist)})</b>",
        f"? Video programmati: <b>{len(res['scheduled'])}</b> (distanza >= {gap_h}h)",
    ]
    for it in res["scheduled"][:15]:
        vid = html.escape(str(it["video_id"]))
        title = html.escape(str(it.get("title", vid))[:50])
        lines.append(f'? <a href="https://youtu.be/{vid}">{title}</a> ? <b>{html.escape(str(it.get("proposed_label", it["proposed_publish_at"])))}</b>')
    if res["skipped"]:
        lines.append(f"? Saltati: <code>{html.escape(', '.join(res['skipped'][:5]))}</code>")
    if res["errors"]:
        lines.append(f"? Errori ({len(res['errors'])}): <code>{html.escape(res['errors'][0][:160])}</code>")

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
                    "text": f"? <b>Errore apply programmazione ({html.escape(PROPOSAL_ID)}):</b>\n<code>{html.escape(str(err)[:240])}</code>",
                    "parse_mode": "HTML",
                },
            )
        raise
