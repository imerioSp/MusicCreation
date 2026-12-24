"""Applica le proposte social approvate."""

import channels
import html
import os
from datetime import datetime, timezone

from core_utils import load_json, save_json, send_telegram_resilient
from state_paths import state_path
import notify_buffer as nb

PROPOSAL_ID = os.environ.get("PROPOSAL_ID", "").strip()
# Retry selettivo: la GUI può chiedere solo alcune piattaforme fallite. Vuoto = tutte.
RETRY_PLATFORMS = [
    p.strip().lower()
    for p in os.environ.get("RETRY_PLATFORMS", "").split(",")
    if p.strip()
]
PROPOSALS_FILE = state_path("social_audit_proposals.json")


def update_buffer_scheduled_post(channel_key: str, post_id: str, new_text: str, platform: str) -> tuple[bool, str]:
    tok_a = os.environ.get("BUFFER_API_TOKEN", "").strip()
    tok_b = channels.buffer_token("channel_b")
    active_token = tok_b if channel_key == "channel_b" else tok_a
    if not active_token:
        return False, "Token Buffer mancante"
    if not post_id:
        return False, "post_id mancante"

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
        with nb.use_buffer_token(active_token):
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
        target.get("channel", "channel_a"),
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
    target_platform = str(target.get("platform") or "").strip().lower()
    if RETRY_PLATFORMS and target_platform and target_platform not in RETRY_PLATFORMS:
        print(
            f"Piattaforma {target_platform} non selezionata per il retry "
            f"({','.join(RETRY_PLATFORMS)}), salto."
        )
        return

    new_status, msg = apply_social_proposal(target)
    target["status"] = new_status
    target["applied_at"] = datetime.now(timezone.utc).isoformat()
    save_json(PROPOSALS_FILE, proposals)
    send_telegram_resilient(msg, log_prefix="SocialApply")
    print(f"✅ Proposta {PROPOSAL_ID} -> {new_status}")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:
        send_telegram_resilient(
            f"❌ <b>Errore apply Social Audit ({html.escape(PROPOSAL_ID)}):</b>\n<code>{html.escape(str(err)[:250])}</code>",
            log_prefix="SocialApply",
        )
        raise
