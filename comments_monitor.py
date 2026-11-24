import html
import json
import os
import time
from typing import Literal
import requests
from google import genai
from google.genai import types
from pydantic import BaseModel

import notify_buffer as nb
import yt_audit_common as yac

GOOGLE_API_KEY = os.environ["GOOGLE_API_KEY"]
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

SEEN_COMMENTS_FILE = "seen_comments.json"
PENDING_REPLIES_FILE = "pending_comment_replies.json"
MODEL = "gemini-3.8-flash"
MAX_REPLIES_PER_RUN = int(os.environ.get("MAX_COMMENT_REPLIES_PER_RUN", "8"))

client = genai.Client(api_key=GOOGLE_API_KEY)


class CommentReplyDecision(BaseModel):
    should_reply: bool
    category: Literal["question", "request_idea_lang", "hype_feedback", "spam_bot", "low_value"]
    reason_it: str
    reply_text: str


def _call_with_retry(fn, retries=3, delays=(5, 15, 30)):
    last_err = None
    for attempt in range(retries):
        try:
            return fn()
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(delays[min(attempt, len(delays) - 1)])
    raise RuntimeError(f"Gemini comments fallito dopo {retries} tentativi: {last_err}") from last_err


def fetch_youtube_new_comments(channel_key: str, seen_ids: set[str]) -> list[dict]:
    """Recupera i commenti recenti sui video del canale YouTube non ancora processati."""
    yt = yac.get_youtube_service(channel_key)
    if not yt:
        return []

    artist_label = "ItPhonk" if channel_key == "itphonk" else "spim ai project"
    own_channel_id = ""
    try:
        me = yt.channels().list(part="id", mine=True).execute()
        if me.get("items"):
            own_channel_id = me["items"][0].get("id", "")
    except Exception:
        own_channel_id = ""

    comments_out = []
    try:
        resp = yt.commentThreads().list(
            part="snippet",
            allThreadsRelatedToChannelId=own_channel_id or "mine",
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
        snip = top.get("snippet") or {}
        author_ch = snip.get("authorChannelId", {}).get("value", "")
        if not cid or cid in seen_ids:
            continue
        if own_channel_id and author_ch == own_channel_id:
            seen_ids.add(cid)
            continue

        vid = snip.get("videoId", "")
        text = str(snip.get("textOriginal") or snip.get("textDisplay") or "").strip()
        if not text:
            continue

        comments_out.append({
            "id": f"yt_{cid}",
            "raw_comment_id": cid,
            "platform": "youtube",
            "channel": channel_key,
            "artist": artist_label,
            "video_id": vid,
            "url": f"https://youtu.be/{vid}?lc={cid}" if vid else "https://youtube.com",
            "author": snip.get("authorDisplayName", "Utente"),
            "text": text[:600],
        })

    return comments_out


def fetch_buffer_new_comments(channel_key: str, seen_ids: set[str]) -> list[dict]:
    """Recupera eventuali nuovi commenti su Instagram e TikTok tramite Buffer GraphQL."""
    tok_spim = os.environ.get("BUFFER_API_TOKEN", "").strip()
    tok_itphonk = os.environ.get("BUFFER_API_ITPHONK", "").strip()
    artist_label = "ItPhonk" if channel_key == "itphonk" else "spim ai project"
    active_token = tok_itphonk if channel_key == "itphonk" else tok_spim
    if not active_token:
        return []

    nb.BUFFER_API_TOKEN = active_token
    try:
        channels = nb.get_buffer_channels()
    except Exception as e:
        print(f"[Buffer Comments] Canali non raggiungibili per {artist_label}: {e}")
        return []

    target_ch = [c for c in channels if str(c.get("service", "")).lower() in ("instagram", "tiktok")]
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
                    if not raw_id or not ctext or uid in seen_ids:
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
            # Alcuni account/piani Buffer non espongono comments via GraphQL: non blocca il flusso
            continue

    return found


def evaluate_comment_with_smm(comment: dict) -> CommentReplyDecision:
    """Valuta se rispondere e genera una risposta perfetta da Social Media Manager nella lingua del commento."""
    artist = comment.get("artist", "spim ai project")
    platform = comment.get("platform", "youtube")
    vibe_guide = (
        "ItPhonk: stile carico, diretto, gym/car edit/meme phonk, rapido e punchy."
        if comment.get("channel") == "itphonk"
        else "spim ai project: stile fresco, ironico, coinvolgente su meme, remix e traduzioni multilingua."
    )

    prompt = f"""
Sei un Senior Social Media Manager per il progetto musicale AI "{artist}" su {platform.upper()}.
Linea editoriale: {vibe_guide}

COMMENTO RICEVUTO:
- Autore: {comment.get('author', 'Utente')}
- Testo: "{comment.get('text', '')}"

Compito:
1. Decidi "should_reply" (true/false):
   - Rispondi (true) se il commento è una domanda, chiede una traduzione/remix/lingua o un nuovo brano, esprime entusiasmo/feedback reale, o coinvolge amici.
   - NON rispondere (false) se è spam, link promozionali/truffe, bot o semplice emoji/parola vuota senza gancio conversazionale.
2. Classifica "category" con uno tra: "question", "request_idea_lang", "hype_feedback", "spam_bot", "low_value".
3. Scrivi "reason_it" (1 frase breve in italiano).
4. Se should_reply=true, scrivi "reply_text" nella STESSA LINGUA del commento (breve, naturale, zero frasi robotiche o hashtag eccessivi; max 220 caratteri su TikTok/IG, max 350 su YouTube; se chiede un brano/lingua ringrazia e segnala che è annotato per i prossimi drop). Se should_reply=false, lascia "reply_text" vuoto "".
"""
    resp = _call_with_retry(
        lambda: client.models.generate_content(
            model=MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=CommentReplyDecision,
            ),
        )
    )
    if resp.parsed is None:
        return CommentReplyDecision(
            should_reply=False,
            category="low_value",
            reason_it="Risposta modello non disponibile",
            reply_text="",
        )
    return resp.parsed


def send_telegram_html(text: str, reply_markup: dict | None = None):
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text[:3900],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    r = requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json=payload, timeout=15)
    if not r.ok:
        payload.pop("parse_mode", None)
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json=payload, timeout=15)


def main():
    seen_map = yac.load_json(SEEN_COMMENTS_FILE, {})
    seen_ids = set(seen_map.get("ids", []))
    pending = yac.load_json(PENDING_REPLIES_FILE, [])

    incoming = []
    for ch in ("itphonk", "spim"):
        incoming.extend(fetch_youtube_new_comments(ch, seen_ids))
        incoming.extend(fetch_buffer_new_comments(ch, seen_ids))

    if not incoming:
        print("Nessun nuovo commento da valutare.")
        seen_map["ids"] = list(seen_ids)[-1000:]
        yac.save_json(SEEN_COMMENTS_FILE, seen_map)
        return

    ts = int(time.time())
    proposed_count = 0

    import re as _re
    for idx, c in enumerate(incoming, start=1):
        seen_ids.add(c["id"])
        if proposed_count >= MAX_REPLIES_PER_RUN:
            continue
        plain_alnum = _re.sub(r"[^\w\s]", "", str(c.get("text") or "")).strip()
        if len(plain_alnum) < 3 and "?" not in str(c.get("text") or ""):
            print(f"[SMM] Pre-filtro salto commento {c['id']}: testo troppo breve/emoji.")
            continue

        decision = evaluate_comment_with_smm(c)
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

        plat_icon = {"youtube": "▶️ YouTube", "instagram": "📸 Instagram", "tiktok": "🎵 TikTok"}.get(c["platform"], c["platform"])
        link_line = f'🔗 <a href="{html.escape(c["url"], quote=True)}">Apri commento</a>\n' if c.get("url") else ""

        msg = (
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
        send_telegram_html(msg, reply_markup=kb)

    seen_map["ids"] = list(seen_ids)[-1000:]
    yac.save_json(SEEN_COMMENTS_FILE, seen_map)
    if len(pending) > 100:
        pending = pending[-100:]
    yac.save_json(PENDING_REPLIES_FILE, pending)
    print(f"Valutati {len(incoming)} nuovi commenti, proposte {proposed_count} risposte su Telegram.")


if __name__ == "__main__":
    main()
