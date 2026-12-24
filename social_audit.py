"""Audit dei contenuti social e generazione delle proposte."""

import channels
import audit_cooldown
import html
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import List

from google import genai
from google.genai import types
from pydantic import BaseModel, Field
import requests

import ai_config
import prompt_registry
from ai.retry import call_with_retry as _shared_call_with_retry
import notify_buffer as nb
import smart_scheduler
from core_utils import clip_text, load_json, save_json
from state_paths import state_path
from scripts import workflow_handoff
from usage_tracker import RunUsageTracker

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

TEXT_MODEL = ai_config.TEXT_MODEL
PROPOSALS_FILE = state_path("social_audit_proposals.json")
PROMPTS_FILE = state_path("social_audit_prompts.json")

MAX_PROPOSALS_PER_CHANNEL = int(os.environ.get("MAX_SOCIAL_PROPOSALS_PER_CHANNEL", "3"))
PENDING_EXPIRE_DAYS = int(os.environ.get("SOCIAL_PENDING_EXPIRE_DAYS", "14"))
COMPACT_AGE_DAYS = int(os.environ.get("SOCIAL_COMPACT_DAYS", "30"))

CTA_KEYWORDS = (
    "salva", "save", "comment", "scrivi", "manda", "send", "share",
    "condividi", "tagga", "link in bio", "ascolta", "voto", "dm", "playlist",
)

_AI_STAGE_CUE_RE = re.compile(
    r"\(\s*(?:regia|cue|voce|voice|intro|outro|beat|drop|sfx|spoken|whisper|synth|fade)\b[^()]*\)",
    re.IGNORECASE,
)

_GENAI_CLIENT = None
_UT = RunUsageTracker("social_audit.py")


def _get_genai_client():
    global _GENAI_CLIENT
    if _GENAI_CLIENT is None:
        api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
        if not api_key:
            raise ValueError("Manca GOOGLE_API_KEY.")
        _GENAI_CLIENT = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
    return _GENAI_CLIENT


class SocialCaptionProposal(BaseModel):
    rationale: str = Field(description="Spiegazione sintetica in italiano (max 200 char) dei miglioramenti SEO/SMM.")
    new_caption: str = Field(description="Caption completa riscritta per il post programmato, inclusi 3-5 hashtag mirati finali.")
    hook_preview: str = Field(description="Prima riga hook (<90 char) estratta dalla nuova caption.")
    target_keywords: List[str] = Field(description="3-6 keyword semantiche principali integrate naturalmente.")


def days_since(iso_str: str) -> float:
    if not iso_str:
        return 999.0
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0)
    except Exception:
        return 999.0


def _call_with_retry(fn, label="Gemini SocialAudit", retries=3, delays=(5, 15, 30)):
    return _shared_call_with_retry(
        fn,
        retries=retries,
        delays=delays,
        on_error=lambda a, r, e: print(f"[!] {label} tentativo {a + 1}/{r} fallito: {e}"),
        error_message=f"{label} fallito dopo {{retries}} tentativi: {{error}}",
    )


def strip_ai_parentheses(text: str) -> str:
    """Rimuove solo parentesi di regia/audio AI preservando URL e tag musicali come (Remix) o il nome del canale."""
    out_lines = []
    for line in str(text or "").splitlines():
        if re.search(r"https?://", line):
            out_lines.append(line)
            continue
        cleaned = _AI_STAGE_CUE_RE.sub("", line)
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
        if cleaned or not line.strip():
            out_lines.append(cleaned)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()


def social_seo_health_score(text: str, platform: str) -> tuple[int, List[str]]:
    """Valuta una caption Instagram/TikTok su scala 0-100 con elenco problemi concreti."""
    raw = str(text or "").strip()
    plat = platform.lower()
    score = 100
    issues: List[str] = []

    if len(raw) < 40:
        score -= 35
        issues.append("Caption troppo breve (<40 caratteri)")

    first_line = raw.splitlines()[0].strip() if raw else ""
    max_hook = 95 if plat == "instagram" else 110
    if len(first_line) > max_hook:
        score -= 15
        issues.append(f"Prima riga hook troppo lunga ({len(first_line)} char)")

    tags = re.findall(r"(?<!\S)#\w+", raw)
    spam_found = [t for t in tags if t.lower() in nb.SPAM_HASHTAGS]
    if spam_found:
        score -= 20
        issues.append(f"Hashtag spam rilevati ({', '.join(spam_found[:3])})")

    if len(tags) == 0:
        score -= 15
        issues.append("Nessun hashtag di nicchia")
    elif len(tags) > 5:
        score -= 15
        issues.append(f"Troppi hashtag ({len(tags)}, consigliati 3-5)")

    low = raw.lower()
    has_cta = ("?" in raw) or any(kw in low for kw in CTA_KEYWORDS)
    if not has_cta:
        score -= 15
        issues.append("Manca CTA per commenti/salvataggi/DM")

    if _AI_STAGE_CUE_RE.search(raw):
        score -= 10
        issues.append("Parentesi di regia/audio nel testo")

    return max(0, min(100, score)), issues


def fetch_buffer_scheduled_posts(org_id: str, channel_id: str, limit: int = 20) -> List[dict]:
    """Legge solo i post 'scheduled' modificabili automaticamente su Buffer via updatePost."""
    if not org_id or not channel_id:
        return []
    query = """
    query GetScheduledAuditPosts($input: PostsInput!) {
      posts(input: $input) {
        edges {
          node {
            id
            text
            dueAt
            status
          }
        }
      }
    }
    """
    try:
        data = nb.buffer_graphql(
            query,
            {"input": {"organizationId": org_id, "filter": {"channelIds": [channel_id], "status": ["scheduled"]}}},
            retries=2,
        )
        edges = (data.get("posts") or {}).get("edges") or []
        posts = []
        for edge in edges[:limit]:
            node = edge.get("node") or {}
            pid = str(node.get("id") or "").strip()
            txt = str(node.get("text") or "").strip()
            if pid and txt:
                posts.append({
                    "post_id": pid,
                    "text": txt,
                    "due_at": str(node.get("dueAt") or ""),
                    "status": "scheduled",
                })
        return posts
    except Exception as e:
        print(f"[SocialAudit] Lettura post scheduled canale {channel_id} saltata: {e}")
        return []


def _update_buffer_post_due_at(post_id: str, new_due_iso: str) -> tuple[bool, str]:
    """Aggiorna il campo dueAt di un post schedulato su Buffer via GraphQL."""
    if not post_id or not new_due_iso:
        return False, "post_id o new_due_iso mancante"

    last_err = "risposta updatePost vuota"
    for input_type, field in (("EditPostInput", "editPost"), ("UpdatePostInput", "updatePost")):
        mutation = f"""
        mutation UpdateScheduledPost($input: {input_type}!) {{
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
            last_err = str(exc)[:140]
            continue
        upd = res.get(field) or {}
        if upd.get("message"):
            last_err = str(upd["message"])[:140]
            continue
        if not upd.get("post"):
            last_err = "risposta updatePost vuota"
            continue
        return True, new_due_iso
    return False, last_err


def enforce_24h_gap_on_scheduled_posts(
    scheduled_posts: list[dict],
    *,
    artist: str = channels.A(),
    platform: str = "instagram",
    market: str = "Italian",
    min_gap_hours: float = 24.0,
    update_fn=None,
) -> list[dict]:
    """
    Verifica che tra un post schedulato e l'altro passino almeno `min_gap_hours` (default 24h).
    Se due post distano meno di 24h, rischedula in automatico quello successivo al primo slot
    libero a distanza >= 24h da tutti gli altri post gia' pianificati.
    """
    if not isinstance(scheduled_posts, list) or len(scheduled_posts) < 2:
        return []

    updater = update_fn or _update_buffer_post_due_at
    gap_sec = max(1.0, float(min_gap_hours)) * 3600.0

    dated: list[tuple[datetime, dict]] = []
    for sp in scheduled_posts:
        if not isinstance(sp, dict):
            continue
        dt_u = smart_scheduler.parse_utc_iso(sp.get("due_at") or sp.get("dueAt") or "")
        if dt_u is not None:
            dated.append((dt_u, sp))

    if len(dated) < 2:
        return []

    dated.sort(key=lambda pair: pair[0])
    booked_utc = [pair[0] for pair in dated]
    actions: list[dict] = []

    for idx in range(1, len(dated)):
        cur_dt, sp = dated[idx]
        prev_dt = booked_utc[idx - 1]
        if (cur_dt - prev_dt).total_seconds() < gap_sec:
            other_booked = [b for j, b in enumerate(booked_utc) if j != idx]
            try:
                new_iso, new_lbl = smart_scheduler.compute_best_schedule(
                    platform=platform,
                    artist=artist,
                    market=market,
                    now_utc=prev_dt,
                    min_lead_hours=min_gap_hours,
                    not_before_utc=prev_dt,
                    booked_datetimes_utc=other_booked,
                    min_gap_hours=min_gap_hours,
                )
            except Exception as exc:
                print(f"[SocialAudit 24h] Scheduler fallito per {sp.get('post_id') or sp.get('id')}: {exc}")
                new_iso, new_lbl = "", ""
            new_dt = smart_scheduler.parse_utc_iso(new_iso)
            if new_dt is None or any(abs((new_dt - b).total_seconds()) < gap_sec for b in other_booked):
                new_dt = prev_dt + timedelta(seconds=gap_sec)
                while any(abs((new_dt - b).total_seconds()) < gap_sec for b in other_booked):
                    new_dt += timedelta(seconds=gap_sec)
                new_iso = new_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
                new_lbl = new_iso

            post_id = str(sp.get("post_id") or sp.get("id") or "")
            ok, detail = updater(post_id, new_iso)
            if ok:
                old_iso = str(sp.get("due_at") or sp.get("dueAt") or "")
                sp["previous_due_at"] = old_iso
                sp["due_at"] = new_iso
                sp["rescheduled_at"] = new_iso
                booked_utc[idx] = new_dt
                actions.append(
                    {
                        "post_id": post_id,
                        "old_due_at": old_iso,
                        "new_due_at": new_iso,
                        "new_label": new_lbl,
                        "status": "rescheduled",
                    }
                )
            else:
                actions.append(
                    {
                        "post_id": post_id,
                        "old_due_at": str(sp.get("due_at") or sp.get("dueAt") or ""),
                        "new_due_at": new_iso,
                        "status": f"failed:{detail}",
                    }
                )

    return actions


def fetch_buffer_sent_post_ids(org_id: str, channel_id: str, limit: int = 30) -> set[str]:
    """Legge gli ID dei post recentemente pubblicati ('sent') su Buffer per chiudere il loop di feedback."""
    if not org_id or not channel_id:
        return set()
    query = """
    query GetSentAuditPosts($input: PostsInput!) {
      posts(input: $input) {
        edges {
          node {
            id
            status
          }
        }
      }
    }
    """
    try:
        data = nb.buffer_graphql(
            query,
            {"input": {"organizationId": org_id, "filter": {"channelIds": [channel_id], "status": ["sent"]}}},
            retries=1,
        )
        edges = (data.get("posts") or {}).get("edges") or []
        return {str((e.get("node") or {}).get("id") or "").strip() for e in edges[:limit] if (e.get("node") or {}).get("id")}
    except Exception as e:
        print(f"[SocialAudit] Verifica post sent canale {channel_id} saltata: {e}")
        return set()


def verify_applied_social_posts(proposals: List[dict], channel_key: str, platform: str, sent_ids: set[str], scheduled_ids: set[str]) -> int:
    """Marca come published_verified i post applicati che risultano effettivamente pubblicati su Buffer."""
    verified = 0
    now_iso = datetime.now(timezone.utc).isoformat()
    for p in proposals:
        if not isinstance(p, dict):
            continue
        if p.get("status") != "applied" or not p.get("post_check_due"):
            continue
        if p.get("channel") != channel_key or p.get("platform") != platform:
            continue
        pid = str(p.get("post_id") or "")
        if not pid:
            continue
        if pid in sent_ids:
            p["published_verified"] = True
            p["post_check_due"] = False
            p["verified_at"] = now_iso
            verified += 1
        elif pid not in scheduled_ids and days_since(p.get("applied_at") or p.get("created_at") or "") >= 7.0:
            # Nessuna conferma reale da Buffer: non marcare come pubblicato solo per tempo trascorso.
            p["post_check_due"] = False
            p["verification_status"] = "unconfirmed_timeout"
            p["published_verified"] = False
            p["verified_at"] = now_iso
    return verified


def generate_caption_proposal(
    artist: str,
    channel_key: str,
    platform: str,
    post: dict,
    issues: List[str],
    prompts_cfg: dict,
) -> SocialCaptionProposal:
    rules = ((prompts_cfg.get("guidelines") or {}).get(channel_key) or {}).get(platform, [])

    prompt = prompt_registry.render_user_prompt(
        "social_audit.analyze",
        variables={
            "v0": artist,
            "v1": platform.upper(),
            "v2": json.dumps(rules, ensure_ascii=False, separators=(',', ':')),
            "v3": str(post.get('text') or '')[:1000],
            "v4": json.dumps(issues, ensure_ascii=False, separators=(',', ':')),
        },
    )

    sys_soc = prompt_registry.compose_system_prompt(
        "social_audit.analyze",
        variables={"artist": artist, "platform": platform.upper()},
        extra_rules=[str(x) for x in (rules or []) if str(x).strip()],
        model_id=TEXT_MODEL,
        include_learned=False,
    )

    def _run():
        cfg = ai_config.build_genai_config(
            system_instruction=sys_soc,
            response_schema=SocialCaptionProposal,
            temperature=0.4,
            thinking_budget=0,
        )
        r, used_m = ai_config.generate_with_fallback(
            _get_genai_client(), TEXT_MODEL, prompt, config=cfg, fallback_model=TEXT_MODEL
        )
        _UT.record_response(ai_config.resolve_used_model(r, used_m), r, extra_kind="text")
        if r.parsed is not None:
            return r.parsed
        return SocialCaptionProposal.model_validate_json(r.text)

    prop = _call_with_retry(_run, label=f"SocialCaption {channel_key}/{platform}")
    cleaned = strip_ai_parentheses(prop.new_caption)
    orig_urls = re.findall(r"https?://\S+", str(post.get("text") or ""))
    missing_urls = [u for u in orig_urls if u not in cleaned]
    if missing_urls:
        cleaned = f"{cleaned}\n\n{' '.join(missing_urls)}".strip()
    prop.new_caption = nb.sanitize_social_copy(cleaned, platform)
    prop.hook_preview = (prop.new_caption.splitlines()[0] if prop.new_caption else prop.hook_preview)[:100]
    return prop


def cleanup_social_proposals(proposals: List[dict]) -> dict:
    expired = 0
    compacted = 0
    for p in proposals:
        age = days_since(p.get("created_at", ""))
        st = str(p.get("status", ""))
        if st == "pending" and age >= PENDING_EXPIRE_DAYS:
            p["status"] = "expired"
            st = "expired"
            expired += 1
        if st not in ("pending", "approved") and age >= COMPACT_AGE_DAYS:
            cur = p.get("current") or {}
            if "text" in cur and len(str(cur.get("text", ""))) > 160:
                cur["text"] = str(cur["text"])[:160] + "…"
                compacted += 1
    return {"expired": expired, "compacted": compacted}


def build_social_card_html(p: dict) -> str:
    plat = str(p.get("platform", "")).upper()
    plat_icon = "📸" if plat == "INSTAGRAM" else "🎵"
    artist = str(p.get("artist", p.get("channel", "")))
    cur = p.get("current") or {}
    prop = p.get("proposed") or {}
    new_cap = str(prop.get("new_caption") or "")
    score_before = int(cur.get("seo_score") or 0)
    score_after, _ = social_seo_health_score(new_cap, plat.lower())
    issues = cur.get("issues") or []

    lines = [
        f"{plat_icon} <b>SOCIAL AUDIT {html.escape(plat)} — {html.escape(artist)}</b>",
        f"📊 SEO {score_before}→<b>{score_after}/100</b>"
        + (f" • 📅 <code>{html.escape(str(cur['due_at'])[:16].replace('T', ' '))}</code>" if cur.get("due_at") else ""),
        "",
        "<b>🔧 Modifica proposta (Auto Buffer):</b>",
        f"• <b>Prima:</b> <i>{html.escape(clip_text(cur.get('text', ''), 140))}</i>",
        f"• <b>Dopo:</b>\n<code>{html.escape(new_cap[:750])}</code>",
    ]
    if issues:
        lines.append(f"• <b>Corregge:</b> {html.escape(clip_text(', '.join(issues), 160))}")
    lines.extend([
        "",
        f"💡 <b>Perché:</b> {html.escape(clip_text(prop.get('rationale', ''), 220))}",
    ])

    out = []
    cur_len = 0
    for ln in lines:
        add = len(ln) + (1 if out else 0)
        if cur_len + add > 3850:
            break
        out.append(ln)
        cur_len += add
    return "\n".join(out)


def send_telegram_card(p: dict):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": build_social_card_html(p),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": {
            "inline_keyboard": [[
                {"text": "✅ OK Applica su Buffer", "callback_data": f"social_ok:{p['id']}"},
                {"text": "❌ KO Scarta", "callback_data": f"social_ko:{p['id']}"},
            ]]
        },
    }
    r = requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json=payload, timeout=15)
    if not r.ok:
        payload.pop("parse_mode", None)
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json=payload, timeout=15)


def main():
    proposals = load_json(PROPOSALS_FILE, [])
    prompts_cfg = load_json(PROMPTS_FILE, {"version": 1, "guidelines": {}})

    gc = cleanup_social_proposals(proposals)
    if any(gc.values()):
        print(f"[SocialAudit GC] {gc}")

    tok_a = os.environ.get("BUFFER_API_TOKEN", "").strip()
    tok_b = channels.buffer_token("channel_b")

    accounts = [
        ("channel_b", channels.B(), tok_b),
        ("channel_a", channels.A(), tok_a),
    ]

    existing_post_ids = {
        str(p.get("post_id") or "")
        for p in proposals
        if p.get("post_id") and p.get("status") in ("pending", "approved", "applied")
    }
    existing_post_ids |= audit_cooldown.extract_modified_ids(
        proposals, id_keys=("post_id", "target_id"), cooldown_days=7.0
    )
    existing_post_ids |= audit_cooldown.load_cross_audit_modified_ids("social", cooldown_days=7.0)

    batch_id = f"sa{int(time.time())}"
    created = []
    scanned_channel_pairs: set[tuple[str, str]] = set()

    hop = workflow_handoff.get_continuation_hop()
    max_hops = workflow_handoff.get_max_continuation_hops(default=4)
    soft_budget_s, hard_budget_s = workflow_handoff.resolve_budget_seconds(
        "SOCIAL_AUDIT_SOFT_BUDGET_S",
        "SOCIAL_AUDIT_HARD_BUDGET_S",
        default_soft_s=420.0,
        default_hard_s=540.0,
    )
    paused_exc: workflow_handoff.TimeBudgetExceeded | None = None
    with workflow_handoff.BudgetGuard(soft_budget_s=soft_budget_s, hard_budget_s=hard_budget_s) as budget:
        try:
            for ch_key, artist, token in accounts:
                if not token:
                    print(f"[SocialAudit] Token Buffer mancante per {artist}, salto.")
                    continue

                with nb.use_buffer_token(token):
                    try:
                        buffer_channels = nb.get_buffer_channels()
                    except Exception as e:
                        print(f"[!] Errore lettura canali Buffer per {artist}: {e}")
                        continue

                    target_channels = [
                        c for c in buffer_channels if str(c.get("service", "")).lower() in ("instagram", "tiktok")
                    ]
                    ch_created = 0

                    for ch in target_channels:
                        budget.check(f"channel:{ch_key}:{ch.get('service', '')}")
                        if ch_created >= MAX_PROPOSALS_PER_CHANNEL:
                            break
                        plat = str(ch.get("service", "")).lower()
                        scanned_channel_pairs.add((ch_key, plat))
                        org_id = ch.get("organizationId", "")
                        buf_ch_id = ch["id"]

                        scheduled_posts = fetch_buffer_scheduled_posts(org_id, buf_ch_id, limit=20)

                        resched_24h = enforce_24h_gap_on_scheduled_posts(
                            scheduled_posts,
                            artist=artist,
                            platform=plat,
                            market="Italian",
                            min_gap_hours=24.0,
                        )
                        for _act in resched_24h:
                            if _act.get("status") == "rescheduled":
                                print(f"[SocialAudit 24h] Rischedulato post {_act['post_id']}: {_act['old_due_at']} -> {_act['new_due_at']}")
                        has_pending_checks = any(
                            isinstance(p, dict) and p.get("status") == "applied" and p.get("post_check_due")
                            and p.get("channel") == ch_key and p.get("platform") == plat
                            for p in proposals
                        )
                        if has_pending_checks:
                            sent_ids = fetch_buffer_sent_post_ids(org_id, buf_ch_id, limit=30)
                            sched_ids = {sp["post_id"] for sp in scheduled_posts}
                            n_ver = verify_applied_social_posts(proposals, ch_key, plat, sent_ids, sched_ids)
                            if n_ver:
                                print(f"[SocialAudit] Verificati pubblicati {n_ver} post ottimizzati ({ch_key}/{plat}).")
                        for post in scheduled_posts:
                            budget.check(f"post:{ch_key}:{plat}:{post.get('post_id', '')}")
                            if ch_created >= MAX_PROPOSALS_PER_CHANNEL:
                                break
                            if post["post_id"] in existing_post_ids:
                                continue
                            sc, issues = social_seo_health_score(post["text"], plat)
                            if sc >= 85:
                                continue
                            try:
                                prop = generate_caption_proposal(artist, ch_key, plat, post, issues, prompts_cfg)
                                pid = f"{batch_id}_{ch_key[:3]}_{plat[:2]}_{len(created) + 1}"
                                rec = {
                                    "id": pid,
                                    "kind": "scheduled_fix",
                                    "batch_id": batch_id,
                                    "channel": ch_key,
                                    "artist": artist,
                                    "platform": plat,
                                    "buffer_channel_id": buf_ch_id,
                                    "post_id": post["post_id"],
                                    "status": "pending",
                                    "created_at": datetime.now(timezone.utc).isoformat(),
                                    "current": {
                                        "text": post["text"],
                                        "due_at": post.get("due_at", ""),
                                        "seo_score": sc,
                                        "issues": issues,
                                    },
                                    "proposed": prop.model_dump(),
                                }
                                proposals.append(rec)
                                created.append(rec)
                                existing_post_ids.add(post["post_id"])
                                ch_created += 1
                                # Salva stato prima della notifica per evitare perdite su errore rete.
                                save_json(PROPOSALS_FILE, proposals)
                                send_telegram_card(rec)
                            except Exception as e:
                                print(f"[!] Errore proposta scheduled {post['post_id']}: {e}")
        except workflow_handoff.TimeBudgetExceeded as exc:
            paused_exc = exc

    save_json(PROPOSALS_FILE, proposals)
    _UT.log_and_persist()
    if paused_exc is not None:
        next_hop = hop + 1
        if next_hop <= max_hops:
            workflow_handoff.write_github_handoff_outputs(
                needs_continue=True,
                next_hop=next_hop,
                phase=paused_exc.phase,
            )
            _post_tg_summary(
                f"⏳ <b>Social Audit in pausa al limite tempo</b> (hop {hop}/{max_hops}, "
                f"fase <code>{html.escape(paused_exc.phase)}</code>).\n"
                f"Avvio automaticamente la continuazione (hop {next_hop}/{max_hops})..."
            )
        else:
            workflow_handoff.write_github_handoff_outputs(
                needs_continue=False,
                next_hop=0,
                phase=paused_exc.phase,
            )
            _post_tg_summary(
                f"⚠️ <b>Social Audit fermato al limite massimo continuazioni</b> ({max_hops} hop)."
            )
        return
    workflow_handoff.write_github_handoff_outputs(needs_continue=False, next_hop=0)
    print(f"[SocialAudit] Completato: generate {len(created)} modifiche automatiche in coda.")
    total_verified = sum(
        1 for item in proposals
        if isinstance(item, dict) and item.get("status") == "applied" and item.get("published_verified")
    )
    channels_scanned = len(scanned_channel_pairs)
    send_social_audit_summary(
        proposals=proposals,
        new_proposals=created,
        verified_count=total_verified,
        channels_scanned=channels_scanned,
    )



def _post_tg_summary(text: str) -> None:
    token = os.getenv("TELEGRAM_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id or not text:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text[:3900],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=15,
        )
    except Exception as e:
        print(f"[SocialAudit] Invio report Telegram fallito: {e}")


def send_social_audit_summary(
    *,
    proposals: list[dict],
    new_proposals: list[dict],
    verified_count: int = 0,
    channels_scanned: int = 0,
) -> str:
    pending = [x for x in proposals if isinstance(x, dict) and x.get("status") == "pending"]
    deltas = [
        int(x.get("seo_delta") or 0)
        for x in proposals
        if isinstance(x, dict) and x.get("status") == "applied" and x.get("seo_delta") is not None
    ]
    avg_delta = f"{sum(deltas) / len(deltas):+.1f}" if deltas else "n/d"

    lines = [
        "📊 <b>Riepilogo Social Audit (Instagram &amp; TikTok)</b>",
        f"• Canali/piattaforme scansionati: <b>{channels_scanned}</b>",
        f"• Nuove proposte SEO create: <b>{len(new_proposals)}</b>",
        f"• Post verificati pubblicati su Buffer: <b>{verified_count}</b>",
        f"• Proposte in attesa (/pending): <b>{len(pending)}</b>",
        f"• Delta SEO medio post applicati: <b>{avg_delta}</b>",
    ]

    if new_proposals:
        lines.append("")
        lines.append("<b>Dettaglio nuove proposte:</b>")
        for item in new_proposals[:6]:
            ch = html.escape(str(item.get("channel") or ""))
            plat = html.escape(str(item.get("platform") or "").upper())
            cur_s = (item.get("current") or {}).get("seo_score", "?")
            hook = html.escape(str(((item.get("proposed") or {}).get("hook_preview") or ""))[:60])
            lines.append(f"• <code>{ch}/{plat}</code> (SEO {cur_s}): {hook}")

    report_text = "\n".join(lines)
    _post_tg_summary(report_text)
    return report_text


if __name__ == "__main__":
    main()
