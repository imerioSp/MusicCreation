import html
import json
import os
from datetime import datetime, timezone
import requests

import notify_buffer as nb

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
PROPOSAL_ID = os.environ.get("PROPOSAL_ID", "").strip()
PROPOSALS_FILE = "social_audit_proposals.json"


def load_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def notify_tg(text: str):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    requests.post(
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
        json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": text[:3900],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=15,
    )


def update_buffer_scheduled_post(channel_key: str, post_id: str, new_text: str, platform: str) -> tuple[bool, str]:
    tok_spim = os.environ.get("BUFFER_API_TOKEN", "").strip()
    tok_itphonk = os.environ.get("BUFFER_API_ITPHONK", "").strip()
    active_token = tok_itphonk if channel_key == "itphonk" else tok_spim
    if not active_token:
        return False, "Token Buffer mancante"

    nb.BUFFER_API_TOKEN = active_token
    clean_text = nb.sanitize_social_copy(new_text, platform)

    mutation = """
    mutation UpdateScheduledPost($input: UpdatePostInput!) {
      updatePost(input: $input) {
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
    try:
        res = nb.buffer_graphql(
            mutation,
            {"input": {"id": post_id, "text": clean_text}},
            retries=2,
        )
        out = res.get("updatePost") or {}
        if out.get("message"):
            return False, str(out["message"])
        return True, "ok"
    except Exception as e:
        return False, str(e)


def apply_social_proposal(target: dict) -> tuple[str, str]:
    kind = target.get("kind", "scheduled_fix")
    plat = str(target.get("platform", "")).upper()
    artist = str(target.get("artist", target.get("channel", "")))
    prop = target.get("proposed") or {}

    if kind == "scheduled_fix":
        new_cap = str(prop.get("new_caption") or "").strip()
        ok, detail = update_buffer_scheduled_post(
            target.get("channel", "spim"),
            str(target.get("post_id") or ""),
            new_cap,
            target.get("platform", "instagram"),
        )
        if ok:
            return "applied", (
                f"✅ <b>Post programmato aggiornato su Buffer!</b>\n"
                f"📱 <b>{html.escape(plat)}</b> ({html.escape(artist)})\n\n"
                f"<code>{html.escape(new_cap[:1200])}</code>"
            )
        return "manual_copy_sent", (
            f"⚠️ <b>Aggiornamento automatico Buffer non riuscito</b> (<code>{html.escape(detail[:120])}</code>).\n"
            f"📱 Copia e incolla questa caption SEO su <b>{html.escape(plat)}</b> ({html.escape(artist)}):\n\n"
            f"<code>{html.escape(new_cap[:1500])}</code>"
        )

    if kind == "bio_seo":
        bio = str(prop.get("new_bio") or "").strip()
        cta = str(prop.get("cta_line") or "").strip()
        return "approved_copy_sent", (
            f"📋 <b>Bio SEO pronta da incollare su {html.escape(plat)} ({html.escape(artist)})</b>\n"
            f"<i>(Instagram/TikTok non consentono modifica bio via API — tocca il blocco per copiare):</i>\n\n"
            f"<code>{html.escape(bio)}</code>\n\n"
            f"🔗 {html.escape(cta)}"
        )

    new_cap = str(prop.get("new_caption") or "").strip()
    return "approved_copy_sent", (
        f"♻️ <b>Caption Rilancio SEO pronta — {html.escape(plat)} ({html.escape(artist)})</b>\n"
        f"<i>Tocca il blocco per copiare e usarla nel re-drop o come commento fissato:</i>\n\n"
        f"<code>{html.escape(new_cap[:1500])}</code>"
    )


def main():
    if not PROPOSAL_ID:
        raise ValueError("PROPOSAL_ID mancante.")

    proposals = load_json(PROPOSALS_FILE, [])
    target = next((p for p in proposals if str(p.get("id")) == PROPOSAL_ID), None)
    if not target:
        raise ValueError(f"Proposta social {PROPOSAL_ID} non trovata.")
    if target.get("status") in ("applied", "approved_copy_sent", "manual_copy_sent"):
        print(f"Proposta {PROPOSAL_ID} già applicata.")
        return

    new_status, msg = apply_social_proposal(target)
    target["status"] = new_status
    target["applied_at"] = datetime.now(timezone.utc).isoformat()
    save_json(PROPOSALS_FILE, proposals)
    notify_tg(msg)
    print(f"✅ Proposta {PROPOSAL_ID} -> {new_status}")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:
        notify_tg(f"❌ <b>Errore apply Social Audit ({html.escape(PROPOSAL_ID)}):</b>\n<code>{html.escape(str(err)[:250])}</code>")
        raise
