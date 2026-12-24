"""Monitoraggio dei commenti YouTube e preparazione delle risposte."""

import channels
from datetime import datetime, timezone
import html
import json
import os
import re
import time
from typing import Literal

from google import genai
from google.genai import types
from pydantic import BaseModel
import requests

import ai_config
import prompt_registry
from ai.retry import call_with_retry
from ai.safety import sanitize_untrusted_draft_reply, wrap_untrusted_text
import notify_buffer as nb
from state_paths import state_path
from usage_tracker import RunUsageTracker
import yt_audit_common as yac

GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY", "").strip()
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

SEEN_COMMENTS_FILE = state_path("seen_comments.json")
PENDING_REPLIES_FILE = state_path("pending_comment_replies.json")
HISTORY_FILE = state_path("history.json")
MODEL = ai_config.TEXT_MODEL
MAX_REPLIES_PER_RUN = int(os.environ.get("MAX_COMMENT_REPLIES_PER_RUN", "8"))
NOTIFY_IF_EMPTY = os.environ.get("NOTIFY_IF_EMPTY", "0").strip().lower() in ("1", "true", "yes")
# Le risposte concluse vengono archiviate a rotazione; quelle ancora in attesa non si toccano.
MAX_TERMINAL_REPLIES_KEPT = 100
TERMINAL_REPLY_STATES = {"sent", "discarded", "spam", "error", "failed"}

SPAM_PATTERNS = ("http://", "https://", "t.me/", "wa.me/", "sub4sub", "check my channel", "telegram.me/")

client = ai_config.get_genai_client(api_key=GOOGLE_API_KEY) if GOOGLE_API_KEY else None
_ut = RunUsageTracker("comments_monitor.py")


class CommentReplyDecision(BaseModel):
    should_reply: bool
    category: Literal["question", "request_idea_lang", "hype_feedback", "spam_bot", "low_value"]
    reason_it: str
    reply_text: str


def _call_with_retry(fn, retries=3, delays=(5, 15, 30)):
    return call_with_retry(
        fn,
        retries=retries,
        delays=delays,
        error_message="Gemini comments fallito dopo {retries} tentativi: {error}",
    )


def _is_obvious_spam_or_empty(text: str) -> bool:
    raw = str(text or "").strip()
    if "?" in raw and not _SPAM_URL_RE.search(raw) and not any(p in raw.lower() for p in SPAM_PATTERNS):
        return False
    if any(p in raw.lower() for p in SPAM_PATTERNS):
        return True
    skip, _ = should_prefilter_skip(raw)
    return skip


def _reply_author_channel_id(reply: dict) -> str:
    """Estrae in modo difensivo l'ID canale dell'autore di una risposta."""
    snippet = (reply or {}).get("snippet") or {}
    return (snippet.get("authorChannelId") or {}).get("value") or ""


def _owner_already_replied_youtube(yt, thread_item: dict, cid: str, own_channel_id: str) -> bool:
    """Ritorna True se il canale proprietario ha già risposto al commento (inline o via comments.list)."""
    if not own_channel_id:
        return False

    inline_replies = ((thread_item.get("replies") or {}).get("comments")) or []
    for rep in inline_replies:
        if _reply_author_channel_id(rep) == own_channel_id:
            return True

    try:
        total_replies = int((thread_item.get("snippet") or {}).get("totalReplyCount") or 0)
    except (TypeError, ValueError):
        total_replies = 0
    if total_replies <= len(inline_replies) or not cid:
        return False

    page_token = None
    for _ in range(10):
        try:
            params = {
                "part": "snippet",
                "parentId": cid,
                "maxResults": 100,
                "textFormat": "plainText",
            }
            if page_token:
                params["pageToken"] = page_token
            rep_resp = yt.comments().list(**params).execute()
        except Exception as exc:
            print(f"[YT Comments] Controllo risposte extra fallito per {cid}: {exc}")
            return False
        for rep in rep_resp.get("items") or []:
            if _reply_author_channel_id(rep) == own_channel_id:
                return True
        page_token = rep_resp.get("nextPageToken")
        if not page_token:
            break

    return False


def fetch_youtube_new_comments(channel_key: str, seen_ids: set[str]) -> list[dict]:
    """Recupera i commenti recenti sui video del canale YouTube non ancora processati."""
    yt = yac.get_youtube_service(channel_key)
    if not yt:
        return []

    artist_label = channels.B() if channel_key == "channel_b" else channels.A()
    own_channel_id = ""
    try:
        me = yt.channels().list(part="id", mine=True).execute()
        if me.get("items"):
            own_channel_id = me["items"][0].get("id", "")
    except Exception:
        own_channel_id = ""

    if not own_channel_id:
        print(f"[YT Comments] Channel ID non risolto per {artist_label}, salto.")
        return []

    comments_out = []
    try:
        resp = yt.commentThreads().list(
            part="snippet,replies",
            allThreadsRelatedToChannelId=own_channel_id,
            maxResults=40,
            order="time",
            textFormat="plainText",
        ).execute()
    except Exception as e:
        print(f"[YT Comments] Errore lettura commenti {artist_label}: {e}")
        return []

    for item in resp.get("items", []):
        top = (item.get("snippet") or {}).get("topLevelComment") or {}
        cid = top.get("id") or item.get("id", "")
        uid = f"yt_{cid}"
        snip = top.get("snippet") or {}
        author_ch = snip.get("authorChannelId", {}).get("value", "")
        if not cid or cid in seen_ids or uid in seen_ids:
            continue
        if author_ch == own_channel_id:
            seen_ids.add(cid)
            seen_ids.add(uid)
            continue

        vid = snip.get("videoId", "")
        text = str(snip.get("textOriginal") or snip.get("textDisplay") or "").strip()
        if not text:
            continue

        if own_channel_id and _owner_already_replied_youtube(yt, item, cid, own_channel_id):
            seen_ids.add(cid)
            seen_ids.add(f"yt_{cid}")
            continue

        comments_out.append({
            "id": uid,
            "raw_comment_id": cid,
            "platform": "youtube",
            "channel": channel_key,
            "artist": artist_label,
            "video_id": vid,
            "url": f"https://youtu.be/{vid}?lc={cid}" if vid else "https://youtube.com",
            "author": snip.get("authorDisplayName", "Utente"),
            "text": text[:600],
            "published_at": str(snip.get("publishedAt") or ""),
        })

    return comments_out


def fetch_buffer_new_comments(channel_key: str, seen_ids: set[str]) -> list[dict]:
    """Recupera eventuali nuovi commenti su Instagram e TikTok tramite Buffer GraphQL."""
    tok_a = os.environ.get("BUFFER_API_TOKEN", "").strip()
    tok_b = channels.buffer_token("channel_b")
    artist_label = channels.B() if channel_key == "channel_b" else channels.A()
    active_token = tok_b if channel_key == "channel_b" else tok_a
    if not active_token:
        return []

    with nb.use_buffer_token(active_token):
        try:
            buffer_channels = nb.get_buffer_channels()
        except Exception as e:
            print(f"[Buffer Comments] Canali non raggiungibili per {artist_label}: {e}")
            return []

        target_ch = [c for c in buffer_channels if str(c.get("service", "")).lower() in ("instagram", "tiktok")]
        if not target_ch:
            return []

        found = []
        query = """
        query GetRecentSentPosts($input: PostsInput!) {
          posts(input: $input) {
            edges {
              node {
                id
                text
                comments {
                  edges {
                    node {
                      id
                      text
                      authorName
                    }
                  }
                }
              }
            }
          }
        }
        """
        for ch in target_ch:
            svc = str(ch.get("service", "")).lower()
            org_id = ch.get("organizationId", "")
            if not org_id:
                continue
            try:
                data = nb.buffer_graphql(
                    query,
                    {"input": {"organizationId": org_id, "filter": {"channelIds": [ch["id"]], "status": ["sent"]}}},
                    retries=1,
                )
                edges = (data.get("posts") or {}).get("edges") or []
                for edge in edges[:10]:
                    node = edge.get("node") or {}
                    post_id = node.get("id", "")
                    c_edges = ((node.get("comments") or {}).get("edges")) or []
                    for c_edge in c_edges:
                        cnode = c_edge.get("node") or {}
                        raw_id = str(cnode.get("id") or "")
                        uid = f"buf_{svc}_{raw_id}"
                        ctext = str(cnode.get("text") or "").strip()
                        if not raw_id or not ctext or uid in seen_ids or raw_id in seen_ids:
                            continue
                        found.append({
                            "id": uid,
                            "raw_comment_id": raw_id,
                            "platform": svc,
                            "channel": channel_key,
                            "artist": artist_label,
                            "post_id": post_id,
                            "url": "",
                            "author": cnode.get("authorName") or f"Utente {svc.title()}",
                            "text": ctext[:600],
                        })
            except Exception:
                continue

        return found


_SPAM_URL_RE = re.compile(r"(?:https?://|www\.|t\.me/|bit\.ly/|whatsapp|telegram\.me)", re.IGNORECASE)


def should_prefilter_skip(text: str) -> tuple[bool, str]:
    """Scarta a costo 0 commenti solo-emoji, troppo brevi (<3 alfanumerici) o spam con link."""
    raw = str(text or "").strip()
    if not raw:
        return True, "Commento vuoto"
    if _SPAM_URL_RE.search(raw):
        return True, "Link promozionale/spam rilevato"
    alnum = re.findall(r"[A-Za-z0-9À-ÿ]", raw)
    if len(alnum) < 3:
        return True, "Solo emoji/simboli senza testo conversazionale"
    return False, ""


def evaluate_comment_with_smm(comment: dict) -> CommentReplyDecision:
    """Valuta se rispondere e genera una risposta SMM nella lingua del commento usando Flash-Lite + thinking=0."""
    skip, skip_reason = should_prefilter_skip(comment.get("text", ""))
    if skip:
        cat = "spam_bot" if "spam" in skip_reason.lower() else "low_value"
        return CommentReplyDecision(should_reply=False, category=cat, reason_it=skip_reason, reply_text="")

    artist = comment.get("artist", channels.A())
    platform = comment.get("platform", "youtube")
    vibe_guide = (
        f"{channels.B()}: stile carico, diretto, gym/car edit/meme phonk, rapido e punchy."
        if channels.is_b(comment.get("channel"))
        else f"{channels.A()}: stile fresco, ironico, coinvolgente su meme, remix e traduzioni multilingua."
    )

    sys_inst = prompt_registry.compose_system_prompt(
        "comments_monitor.smm_reply",
        variables={"artist": artist, "platform": platform.upper(), "vibe_guide": vibe_guide},
        extra_rules=[
            'FORMULA OBBLIGATORIA "Acknowledge + Micro-Domanda": VIETATO scrivere risposte chiuse (es. solo "Grazie!"). '
            'Riconosci sempre il commento e chiudi con una micro-domanda breve per stimolare una seconda risposta '
            '(es. "Grazie! La preferisci normale o Slowed + Reverb? 🔥").',
        ],
        model_id=ai_config.LITE_MODEL,
    )
    untrusted_comment_block = wrap_untrusted_text(
        "untrusted_comment",
        json.dumps(
            {"author": comment.get("author", "Utente"), "text": comment.get("text", "")},
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        max_chars=900,
    )
    user_payload = prompt_registry.render_user_prompt(
        "comments_monitor.smm_reply",
        variables={
            "platform": platform.upper(),
            "artist": artist,
            "untrusted_comment_block": untrusted_comment_block,
        },
        fallback_text=untrusted_comment_block,
    )
    cfg = ai_config.build_genai_config(
        system_instruction=sys_inst,
        response_schema=CommentReplyDecision,
        temperature=0.1,
        thinking_budget=0,
    )
    resp, used_model = _call_with_retry(
        lambda: ai_config.generate_with_fallback(
            client,
            ai_config.LITE_MODEL,
            user_payload,
            config=cfg,
            fallback_model=ai_config.LITE_MODEL,
            task_kind="triage",
        )
    )
    _ut.record_response(used_model, resp, extra_kind='text')
    if resp.parsed is None:
        return CommentReplyDecision(
            should_reply=False,
            category="low_value",
            reason_it="Risposta modello non disponibile",
            reply_text="",
        )
    decision = resp.parsed
    if decision.should_reply and decision.reply_text:
        clean_reply, safety_flags = sanitize_untrusted_draft_reply(decision.reply_text, allowed_urls=())
        if safety_flags:
            return CommentReplyDecision(
                should_reply=False,
                category="spam_bot",
                reason_it=f"Bozza bloccata da guardrail anti-injection ({', '.join(safety_flags[:2])})",
                reply_text="",
            )
        decision = decision.model_copy(update={"reply_text": clean_reply})
    return decision




_LANG_MARKET_HINTS = (
    ("spagnol", "Spanish"), ("spanish", "Spanish"), ("español", "Spanish"),
    ("ceco", "Czech"), ("czech", "Czech"), ("česk", "Czech"),
    ("tedesc", "German"), ("german", "German"), ("deutsch", "German"),
    ("frances", "French"), ("french", "French"), ("français", "French"),
    ("ingles", "English"), ("english", "English"),
    ("italian", "Italian"), ("polacc", "Polish"), ("polish", "Polish"),
)
_TRANSLATION_REQ_KW = ("traduz", "traduc", "translat", "versione in", "version in", "in lingua")


def build_fan_request_idea(comment: dict, decision: CommentReplyDecision, ts: int, idx: int) -> dict | None:
    """Converte un commento `request_idea_lang` in un record idea compatibile con history.json e webhook.py."""
    if getattr(decision, "category", "") != "request_idea_lang":
        return None
    raw_text = re.sub(r"\s+", " ", str(comment.get("text") or "")).strip()
    if not raw_text:
        return None
    low = raw_text.lower()

    detected_market = "Italian"
    has_lang_hint = False
    for kw, market_name in _LANG_MARKET_HINTS:
        if kw in low:
            detected_market = market_name
            has_lang_hint = True
            break

    is_trans_req = has_lang_hint or any(kw in low for kw in _TRANSLATION_REQ_KW)
    is_channel_b = channels.is_b(comment.get("channel"))

    if is_trans_req and not is_channel_b:
        channel_lbl = f"{channels.A()} (Traduzioni)"
        genre_lbl = "Pop / Dance"
    elif is_channel_b:
        channel_lbl = channels.B()
        genre_lbl = "Brazilian Phonk / Funk"
    else:
        channel_lbl = channels.A()
        genre_lbl = "Eurodance / Meme Dance"

    author = re.sub(r"\s+", " ", str(comment.get("author") or "Fan")).strip()[:40]
    short_req = raw_text[:68].rstrip(" .,;:")
    title = f"Fan Request: {short_req}"
    prompt_txt = (
        f"Create a high-energy {genre_lbl} track for {detected_market} audience inspired by this fan request: "
        f"{raw_text[:220]}"
    )

    return {
        "id": f"fan_{ts}_{idx}",
        "status": "proposed",
        "source": "fan_comment",
        "source_comment_id": str(comment.get("raw_comment_id") or comment.get("id") or ""),
        "source_platform": str(comment.get("platform") or "youtube"),
        "source_url": str(comment.get("url") or ""),
        "source_author": author,
        "channel": channel_lbl,
        "priority": "ALTA",
        "title": title,
        "genre": genre_lbl,
        "market": detected_market,
        "summary": f"Richiesta fan ({author}): {decision.reason_it or raw_text[:140]}",
        "prompt": prompt_txt,
    }


def build_fan_idea_telegram_card(idea: dict) -> tuple[str, dict]:
    """Costruisce messaggio HTML e pulsanti 1-tap compatibili con api/webhook.py."""
    iid = str(idea.get("id") or "")
    is_trans = "traduz" in str(idea.get("channel") or "").lower()
    link_line = (
        f'🔗 <a href="{html.escape(str(idea["source_url"]), quote=True)}">Commento originale</a>\n'
        if idea.get("source_url")
        else ""
    )
    text = (
        f"💬 <b>RICHIESTA FAN — Nuova Idea Pronta</b>\n"
        f"{link_line}"
        f"🎤 <b>Canale:</b> {html.escape(str(idea.get('channel', '')))} | "
        f"🎵 {html.escape(str(idea.get('genre', '')))} | "
        f"🌍 {html.escape(str(idea.get('market', 'Italian')))}\n"
        f"📌 <b>{html.escape(str(idea.get('title', '')))}</b>\n"
        f"📝 <i>{html.escape(str(idea.get('summary', ''))[:240])}</i>"
    )
    if is_trans:
        kb = {
            "inline_keyboard": [
                [
                    {"text": "🤖 Notifica Grok", "callback_data": f"approve_grok:{iid}"},
                    {"text": "⚡ Crea Autonomamente", "callback_data": f"approve_auto:{iid}"},
                ],
                [{"text": "❌ Scarta", "callback_data": f"reject:{iid}"}],
            ]
        }
    else:
        kb = {
            "inline_keyboard": [[
                {"text": "✅ Approva e Genera", "callback_data": f"approve:{iid}"},
                {"text": "❌ Scarta", "callback_data": f"reject:{iid}"},
            ]]
        }
    return text, kb


_HTML_TAG_RE = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9-]*)(?:\s[^>]*)?(/?)>")
_HTML_VOID_TAGS = {"br", "hr", "img"}


def _truncate_html(text: str, limit: int = 3900) -> str:
    """Tronca senza spezzare tag/entità e chiude i tag HTML rimasti aperti."""
    raw = str(text or "")
    if len(raw) <= limit:
        return raw
    cut = raw[:limit]
    # Non tagliare dentro un tag aperto.
    if cut.rfind("<") > cut.rfind(">"):
        cut = cut[: cut.rfind("<")]
    # Non tagliare dentro un'entità HTML (&...;).
    amp, semi = cut.rfind("&"), cut.rfind(";")
    if amp > semi and ";" not in cut[amp:]:
        cut = cut[:amp]

    open_tags: list[str] = []
    for match in _HTML_TAG_RE.finditer(cut):
        closing, name, self_closing = match.group(1), match.group(2).lower(), match.group(3)
        if self_closing or name in _HTML_VOID_TAGS:
            continue
        if closing:
            if name in open_tags:
                while open_tags and open_tags.pop() != name:
                    pass
        else:
            open_tags.append(name)
    closures = "".join(f"</{name}>" for name in reversed(open_tags))
    return f"{cut}…{closures}"


def send_telegram_html(text: str, reply_markup: dict | None = None) -> bool:
    """Invia un messaggio HTML; senza credenziali o su errore di rete non solleva."""
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("[!] Telegram non configurato (token/chat_id): notifica saltata.")
        return False
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": _truncate_html(text),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    try:
        r = requests.post(url, json=payload, timeout=15)
        if not r.ok:
            payload.pop("parse_mode", None)
            requests.post(url, json=payload, timeout=15)
    except requests.RequestException as e:
        print(f"[!] Invio Telegram fallito: {e}")
        return False
    return True


def _parse_iso_utc(raw: str) -> datetime | None:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def prioritize_golden_hour_comments(
    comments: list[dict],
    history_items: list | None = None,
    *,
    now_utc: datetime | None = None,
    golden_hours: float = 2.0,
) -> list[dict]:
    """
    Marca `is_golden_hour=True` e porta in testa i commenti arrivati nelle prime `golden_hours` ore
    dalla pubblicazione del video/Reel (o commentati negli ultimi 120 minuti).
    """
    now_dt = now_utc or datetime.now(timezone.utc)
    window_sec = max(60.0, float(golden_hours) * 3600.0)

    vid_pub_map: dict[str, datetime] = {}
    for h in history_items or []:
        if not isinstance(h, dict):
            continue
        pub_dt = _parse_iso_utc(str(h.get("yt_published_at") or ""))
        if not pub_dt:
            continue
        for vid in h.get("youtube_video_ids") or []:
            if vid:
                vid_pub_map[str(vid)] = pub_dt

    scored: list[tuple[int, float, int, dict]] = []
    for idx, c in enumerate(comments or []):
        if not isinstance(c, dict):
            continue
        c_dt = _parse_iso_utc(str(c.get("published_at") or ""))
        v_dt = vid_pub_map.get(str(c.get("video_id") or ""))
        is_gh = False
        if v_dt and c_dt and 0.0 <= (c_dt - v_dt).total_seconds() <= window_sec:
            is_gh = True
        elif v_dt and not c_dt and 0.0 <= (now_dt - v_dt).total_seconds() <= window_sec:
            is_gh = True
        elif c_dt and 0.0 <= (now_dt - c_dt).total_seconds() <= window_sec:
            is_gh = True

        rec = dict(c)
        rec["is_golden_hour"] = is_gh
        recency = c_dt.timestamp() if c_dt else 0.0
        scored.append((1 if is_gh else 0, recency, -idx, rec))

    scored.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    return [x[3] for x in scored]


def _prune_pending_replies(pending: list) -> list:
    """Limita solo le risposte concluse: quelle in attesa non vanno mai troncate."""
    kept_reversed = []
    terminal_kept = 0
    for item in reversed(pending):
        status = str(item.get("status") or "").strip().lower() if isinstance(item, dict) else ""
        if status in TERMINAL_REPLY_STATES:
            terminal_kept += 1
            if terminal_kept > MAX_TERMINAL_REPLIES_KEPT:
                continue
        kept_reversed.append(item)
    return list(reversed(kept_reversed))


def _regenerate_requested_replies(pending: list, *, max_items: int = 5) -> int:
    """Rigenera le bozze richieste dalla GUI (B-02).

    Per ogni item con ``regenerate_requested`` richiama lo stesso valutatore SMM
    del monitor. La vecchia bozza finisce in ``previous_drafts``; se la nuova
    valutazione non produce testo, il motivo resta in ``regenerate_error``.
    Ritorna quanti item sono stati processati.
    """
    processed = 0
    for item in pending:
        if not isinstance(item, dict) or not item.get("regenerate_requested"):
            continue
        if processed >= max_items:
            break
        processed += 1
        item["regenerate_requested"] = False
        original = str(item.get("original_comment") or "").strip()
        if not original:
            item["regenerate_error"] = "commento originale mancante"
            continue
        comment = {
            "id": str(item.get("raw_comment_id") or item.get("id") or ""),
            "raw_comment_id": str(item.get("raw_comment_id") or ""),
            "platform": str(item.get("platform") or "youtube"),
            "channel": str(item.get("channel") or ""),
            "artist": str(item.get("artist") or ""),
            "text": original,
            "author": str(item.get("author") or "Utente"),
            "video_id": str(item.get("video_id") or ""),
            "post_id": str(item.get("post_id") or ""),
            "url": str(item.get("url") or ""),
        }
        try:
            decision = evaluate_comment_with_smm(comment)
        except Exception as exc:
            item["regenerate_error"] = f"valutazione fallita: {str(exc)[:180]}"
            continue
        old_text = str(item.get("reply_text") or "").strip()
        if old_text:
            history = item.get("previous_drafts") if isinstance(item.get("previous_drafts"), list) else []
            history.append({
                "reply_text": old_text,
                "tone": item.get("tone"),
                "at": datetime.now(timezone.utc).isoformat(),
            })
            item["previous_drafts"] = history[-10:]
        if decision.should_reply and decision.reply_text.strip():
            item["reply_text"] = decision.reply_text.strip()
            item["category"] = decision.category
            item["reason_it"] = decision.reason_it
            item["tone"] = "auto"
            item["regenerated_at"] = datetime.now(timezone.utc).isoformat()
            item.pop("regenerate_error", None)
        else:
            item["regenerate_error"] = decision.reason_it or "nessuna bozza proposta"
    return processed


def main():
    seen_map = yac.load_json(SEEN_COMMENTS_FILE, {})
    seen_order = list(dict.fromkeys(seen_map.get("ids", [])))
    seen_ids = set(seen_order)
    pending = yac.load_json(PENDING_REPLIES_FILE, [])
    if _regenerate_requested_replies(pending):
        yac.save_json(PENDING_REPLIES_FILE, _prune_pending_replies(pending))
    for _p in pending:
        if isinstance(_p, dict) and _p.get("raw_comment_id"):
            _rcid = str(_p["raw_comment_id"])
            seen_ids.add(_rcid)
            if _p.get("platform") == "youtube":
                seen_ids.add(f"yt_{_rcid}")
            elif _p.get("platform"):
                seen_ids.add(f"buf_{_p['platform']}_{_rcid}")

    incoming = []
    for ch in ("channel_b", "channel_a"):
        incoming.extend(fetch_youtube_new_comments(ch, seen_ids))
        incoming.extend(fetch_buffer_new_comments(ch, seen_ids))

    for new_id in sorted(seen_ids):
        if new_id not in seen_order:
            seen_order.append(new_id)

    if not incoming:
        print("Nessun nuovo commento da valutare.")
        seen_map["ids"] = seen_order[-1000:]
        yac.save_json(SEEN_COMMENTS_FILE, seen_map)
        if NOTIFY_IF_EMPTY:
            send_telegram_html("💬 <b>Controllo Commenti completato:</b> nessun nuovo commento da valutare su YouTube, Instagram o TikTok.")
        return

    ts = int(time.time())
    proposed_count = 0
    history_raw = yac.load_json(HISTORY_FILE, [])
    history_items = history_raw if isinstance(history_raw, list) else []
    existing_fan_cids = {
        str(h.get("source_comment_id") or "")
        for h in history_items
        if isinstance(h, dict) and h.get("source_comment_id")
    }
    fan_ideas_added = 0
    incoming = prioritize_golden_hour_comments(incoming, history_items)

    def _mark_seen(comment: dict) -> None:
        for k_id in (comment.get("id"), comment.get("raw_comment_id", "")):
            if k_id and k_id not in seen_ids:
                seen_ids.add(k_id)
                seen_order.append(k_id)

    for idx, c in enumerate(incoming, start=1):
        # Cap per-run: oltre il limite NON marchiamo seen, così il commento
        # viene rivalutato al prossimo run invece di essere perso.
        if proposed_count >= MAX_REPLIES_PER_RUN:
            print(f"[SMM] Cap {MAX_REPLIES_PER_RUN} risposte/run raggiunto: commento {c['id']} rimandato al prossimo run.")
            continue
        if _is_obvious_spam_or_empty(c.get("text", "")):
            _mark_seen(c)
            print(f"[SMM] Pre-filtro salto commento {c['id']}: testo breve/emoji o link spam.")
            continue

        decision = evaluate_comment_with_smm(c)
        # Marchiamo seen solo dopo la valutazione: un errore lascia il commento riprovabile.
        _mark_seen(c)
        if not decision.should_reply or not decision.reply_text.strip():
            print(f"[SMM] Salto commento {c['id']} ({decision.category}): {decision.reason_it}")
            continue

        rep_id = f"c_{ts}_{idx}"
        record = {
            "id": rep_id,
            "status": "pending",
            "timestamp": ts,
            "platform": c["platform"],
            "channel": c["channel"],
            "artist": c["artist"],
            "raw_comment_id": c["raw_comment_id"],
            "video_id": c.get("video_id", ""),
            "post_id": c.get("post_id", ""),
            "url": c.get("url", ""),
            "author": c.get("author", "Utente"),
            "original_comment": c["text"],
            "category": decision.category,
            "reason_it": decision.reason_it,
            "reply_text": decision.reply_text.strip(),
        }
        pending.append(record)
        proposed_count += 1
        # Salva stato prima della notifica per evitare duplicati se Telegram fallisce.
        yac.save_json(PENDING_REPLIES_FILE, _prune_pending_replies(pending))
        yac.save_json(SEEN_COMMENTS_FILE, seen_map)

        plat_icon = {"youtube": "▶️ YouTube", "instagram": "📸 Instagram", "tiktok": "🎵 TikTok"}.get(c["platform"], c["platform"])
        link_line = f'🔗 <a href="{html.escape(c["url"], quote=True)}">Apri commento</a>\n' if c.get("url") else ""

        msg = (
            f"{'⚡ <b>GOLDEN HOUR</b> • ' if c.get('is_golden_hour') else ''}"
            f"💬 <b>Nuovo Commento — {plat_icon} ({html.escape(c['artist'])})</b>\n"
            f"{link_line}"
            f"👤 <b>{html.escape(record['author'])}</b> • <i>{html.escape(decision.reason_it)}</i>\n"
            f"<blockquote>{html.escape(record['original_comment'])}</blockquote>\n"
            f"<b>🤖 Risposta SMM proposta:</b>\n"
            f"<code>{html.escape(record['reply_text'])}</code>"
        )
        kb = {
            "inline_keyboard": [[
                {"text": "📤 Invia Risposta", "callback_data": f"reply_send:{rep_id}"},
                {"text": "🗑️ Ignora", "callback_data": f"reply_trash:{rep_id}"},
            ]]
        }
        try:
            send_telegram_html(msg, reply_markup=kb)
        except Exception as e:
            print(f"[!] Errore notifica Telegram commento {rep_id}: {e}")

        # Fan Request -> Idea Pipeline automatica
        fan_idea = build_fan_request_idea(c, decision, ts, idx)
        if fan_idea and fan_idea["source_comment_id"] not in existing_fan_cids:
            history_items.append(fan_idea)
            existing_fan_cids.add(fan_idea["source_comment_id"])
            fan_ideas_added += 1
            yac.save_json(HISTORY_FILE, history_items)
            f_msg, f_kb = build_fan_idea_telegram_card(fan_idea)
            try:
                send_telegram_html(f_msg, reply_markup=f_kb)
            except Exception as e:
                print(f"[!] Errore notifica Telegram fan idea {rep_id}: {e}")

    if fan_ideas_added > 0:
        print(f"Aggiunte {fan_ideas_added} richieste fan come nuove idee in {HISTORY_FILE}.")

    seen_map["ids"] = seen_order[-1000:]
    yac.save_json(SEEN_COMMENTS_FILE, seen_map)
    yac.save_json(PENDING_REPLIES_FILE, _prune_pending_replies(pending))
    _ut.log_and_persist()
    if proposed_count == 0 and NOTIFY_IF_EMPTY:
        send_telegram_html(
            f"💬 <b>Controllo Commenti completato:</b> valutati {len(incoming)} commenti, nessuna risposta SMM necessaria."
        )
    print(f"Valutati {len(incoming)} nuovi commenti, proposte {proposed_count} risposte su Telegram.")


if __name__ == "__main__":
    main()
