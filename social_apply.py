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
    if not post_id:
        return False, "post_id mancante"

    nb.BUFFER_API_TOKEN = active_token
    clean_text = nb.sanitize_social_copy(new_text, platform)

    mutation = """
    mutation EditScheduledPost($input: EditPostInput!) {
      editPost(input: $input) {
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
        out = res.get("editPost") or res.get("updatePost") or {}
        if out.get("message"):
            return False, str(out["message"])
        return True, "ok"
    except Exception as e:
        return False, str(e)


def apply_social_proposal(target: dict) -> tuple[str, str]:
    plat_raw = str(target.get("platform", "instagram")).lower()
    plat = plat_raw.upper()
    artist = str(target.get("artist", target.get("channel", "")))
    cur = target.get("current") or {}
    prop = target.get("proposed") or {}
    new_cap = str(prop.get("new_caption") or "").strip()
    if not new_cap:
        raise ValueError("Caption proposta vuota.")

    ok, detail = update_buffer_scheduled_post(
        target.get("channel", "spim"),
        str(target.get("post_id") or ""),
        new_cap,
        plat_raw,
    )
    if not ok:
        raise RuntimeError(f"Aggiornamento Buffer fallito: {detail}")

    score_before = int(cur.get("seo_score") or 0)
    score_after = score_before
    try:
        import social_audit as sa
        score_after, _ = sa.social_seo_health_score(new_cap, plat_raw)
    except Exception:
        pass

    target["pre_snapshot"] = {
        "text_before": str(cur.get("text") or "")[:500],
        "seo_score_before": score_before,
        "due_at": str(cur.get("due_at") or ""),
    }
    target["seo_score_after"] = int(score_after)
    target["seo_delta"] = int(score_after) - score_before
    target["post_check_due"] = True
    target["published_verified"] = False

    delta_txt = f" (SEO {score_before} → <b>{score_after}/100</b>)" if score_before else ""
    return "applied", (
        f"✅ <b>Post programmato aggiornato automaticamente su Buffer!</b>{delta_txt}\n"
        f"📱 <b>{html.escape(plat)}</b> ({html.escape(artist)})\n\n"
        f"<code>{html.escape(new_cap[:1200])}</code>"
    )


def main():
    if not PROPOSAL_ID:
        raise ValueError("PROPOSAL_ID mancante.")

    proposals = load_json(PROPOSALS_FILE, [])
    target = next((p for p in proposals if str(p.get("id")) == PROPOSAL_ID), None)
    if not target:
        raise ValueError(f"Proposta social {PROPOSAL_ID} non trovata.")
    if target.get("status") == "applied":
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
