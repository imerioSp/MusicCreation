import html
import json
import os
import re
import time
from datetime import datetime, timezone
from typing import List, Optional

import requests
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

import notify_buffer as nb

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

TEXT_MODEL = "gemini-3.8-flash"
PROPOSALS_FILE = "social_audit_proposals.json"
PROMPTS_FILE = "social_audit_prompts.json"
HISTORY_FILE = "history.json"

MAX_PROPOSALS_PER_CHANNEL = int(os.environ.get("MAX_SOCIAL_PROPOSALS_PER_CHANNEL", "2"))
PENDING_EXPIRE_DAYS = int(os.environ.get("SOCIAL_PENDING_EXPIRE_DAYS", "14"))
COMPACT_AGE_DAYS = int(os.environ.get("SOCIAL_COMPACT_DAYS", "30"))
BIO_COOLDOWN_DAYS = int(os.environ.get("SOCIAL_BIO_COOLDOWN_DAYS", "30"))

CTA_KEYWORDS = (
    "salva", "save", "comment", "scrivi", "manda", "send", "share",
    "condividi", "tagga", "link in bio", "ascolta", "voto", "dm", "playlist",
)

_GENAI_CLIENT = None


def _get_genai_client():
    global _GENAI_CLIENT
    if _GENAI_CLIENT is None:
        api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
        if not api_key:
            raise ValueError("Manca GOOGLE_API_KEY.")
        _GENAI_CLIENT = genai.Client(api_key=api_key)
    return _GENAI_CLIENT


class SocialCaptionProposal(BaseModel):
    rationale: str = Field(description="Spiegazione sintetica in italiano (max 220 char) dei miglioramenti SEO/SMM.")
    new_caption: str = Field(description="Caption completa riscritta secondo le regole SEO di piattaforma, inclusi 3-5 hashtag mirati finali.")
    hook_preview: str = Field(description="Prima riga hook (<90 char) estratta dalla nuova caption.")
    target_keywords: List[str] = Field(description="3-6 keyword semantiche principali integrate naturalmente nella caption.")


class SocialBioProposal(BaseModel):
    rationale: str = Field(description="Spiegazione sintetica in italiano del posizionamento scelto.")
    new_bio: str = Field(description="Bio SEO pronta da incollare (max 150 char Instagram, max 80 char TikTok).")
    cta_line: str = Field(description="Breve nota per il Link-in-Bio consigliato.")


def load_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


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
    last_err = None
    for attempt in range(retries):
        try:
            return fn()
        except Exception as e:
            last_err = e
            print(f"[!] {label} tentativo {attempt + 1}/{retries} fallito: {e}")
            if attempt < retries - 1:
                time.sleep(delays[min(attempt, len(delays) - 1)])
    raise RuntimeError(f"{label} fallito dopo {retries} tentativi: {last_err}") from last_err


_AI_STAGE_CUE_RE = re.compile(
    r"\(\s*(?:regia|cue|voce|voice|intro|outro|beat|drop|sfx|spoken|whisper|synth|fade)\b[^()]*\)",
    re.IGNORECASE,
)


def strip_ai_parentheses(text: str) -> str:
    """Rimuove solo parentesi di regia/audio AI preservando URL e tag musicali come (Remix) o (ItPhonk)."""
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
        issues.append("Parentesi di regia/rumore nel testo")

    return max(0, min(100, score)), issues


def fetch_buffer_posts(org_id: str, channel_id: str, status: str, limit: int = 15) -> List[dict]:
    """Legge i post 'scheduled' o 'sent' da Buffer GraphQL."""
    if not org_id or not channel_id:
        return []
    query = """
    query GetAuditPosts($input: PostsInput!) {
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
            {"input": {"organizationId": org_id, "filter": {"channelIds": [channel_id], "status": [status]}}},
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
                    "status": str(node.get("status") or status),
                })
        return posts
    except Exception as e:
        print(f"[SocialAudit] Lettura post {status} canale {channel_id} saltata: {e}")
        return []


def generate_caption_proposal(
    artist: str,
    channel_key: str,
    platform: str,
    post: dict,
    issues: List[str],
    kind: str,
    prompts_cfg: dict,
) -> SocialCaptionProposal:
    rules = ((prompts_cfg.get("guidelines") or {}).get(channel_key) or {}).get(platform, [])
    mode_note = (
        "Questo post è PROGRAMMATO IN CODA: riscrivi la caption per massimizzare la reach organica prima della pubblicazione."
        if kind == "scheduled_fix"
        else "Questo post è GIÀ STATO PUBBLICATO con SEO debole: proponi una nuova caption con angolo fresco pronta per un rilancio/re-drop o commento fissato."
    )

    prompt = f"""
Sei un Senior Social Media Manager & SEO Specialist per il progetto musicale AI "{artist}" su {platform.upper()}.
{mode_note}

LINEE GUIDA SMM/SEO PER {artist.upper()} SU {platform.upper()}:
{json.dumps(rules, ensure_ascii=False)}

CAPTION ATTUALE:
"{post.get('text', '')[:1200]}"

PROBLEMI SEO RILEVATI:
{json.dumps(issues, ensure_ascii=False)}

REGOLE RIGIDE DI OUTPUT:
1. Mantieni la lingua coerente con il brano/caption originale (prevalentemente italiano o inglese del target).
2. Prima riga hook ultra-chiara e ricercabile (<90 caratteri su Instagram, <100 su TikTok) con keyword esatta del brano/genere/use-case.
3. Includi una CTA concreta (su TikTok: commento/salvataggio; su Instagram: invio in DM a un amico / salvataggio).
4. Chiudi con 3-5 hashtag di nicchia ultra-mirati. VIETATO usare hashtag spam (#fyp, #foryou, #viral, #trending, #reels, #explorepage, #instagood).
5. VIETATO usare parentesi di regia AI (...) o markup Markdown (**).
6. Preserva eventuali URL già presenti nella caption originale.
"""

    def _run():
        r = _get_genai_client().models.generate_content(
            model=TEXT_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=SocialCaptionProposal,
            ),
        )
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


def generate_bio_proposal(artist: str, channel_key: str, platform: str, recent_titles: List[str]) -> SocialBioProposal:
    max_len = 150 if platform == "instagram" else 80
    prompt = f"""
Sei un Senior Social Media Manager. Scrivi una Bio profilo SEO ad altissima conversione per "{artist}" su {platform.upper()}.
Ultime uscite del progetto: {json.dumps(recent_titles[:5], ensure_ascii=False)}

VINCOLI RIGIDI:
- Lunghezza MASSIMA assoluta: {max_len} caratteri (spazi ed emoji inclusi).
- Posizionamento chiaro + keyword ricercabili nella nicchia ({'Italian Phonk, Brazilian Funk, Drift Phonk' if channel_key == 'itphonk' else 'AI Music, Eurodance, Meme Hits, Traduzioni Multilingua'}).
- Ultima riga con CTA verso Link in Bio (Spotify & YouTube).
- Zero parentesi di regia, zero Markdown.
"""

    def _run():
        r = _get_genai_client().models.generate_content(
            model=TEXT_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=SocialBioProposal,
            ),
        )
        if r.parsed is not None:
            return r.parsed
        return SocialBioProposal.model_validate_json(r.text)

    prop = _call_with_retry(_run, label=f"SocialBio {channel_key}/{platform}")
    prop.new_bio = strip_ai_parentheses(prop.new_bio)[:max_len]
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


def _clip(text: str, limit: int) -> str:
    s = " ".join(str(text or "").split())
    return (s[: limit - 1] + "…") if len(s) > limit else s


def build_social_card_html(p: dict) -> str:
    plat = str(p.get("platform", "")).upper()
    plat_icon = "📸" if plat == "INSTAGRAM" else "🎵"
    artist = str(p.get("artist", p.get("channel", "")))
    kind = p.get("kind", "scheduled_fix")
    cur = p.get("current") or {}
    prop = p.get("proposed") or {}

    if kind == "bio_seo":
        lines = [
            f"{plat_icon} <b>AUDIT BIO SEO — {html.escape(artist)} ({html.escape(plat)})</b>",
            f"<i>{html.escape(_clip(prop.get('rationale', ''), 240))}</i>",
            "",
            f"<b>Bio pronta ({len(prop.get('new_bio', ''))} char):</b>",
            f"<code>{html.escape(prop.get('new_bio', ''))}</code>",
            "",
            f"🔗 <b>Link-in-Bio:</b> {html.escape(_clip(prop.get('cta_line', ''), 140))}",
        ]
    else:
        badge = "⏰ POST IN CODA (Modifica automatica Buffer)" if kind == "scheduled_fix" else "♻️ RILANCIO POST (Copy pronto)"
        due_line = f"📅 <b>Slot:</b> <code>{html.escape(cur.get('due_at', ''))}</code>" if cur.get("due_at") else ""
        issues_txt = ", ".join(cur.get("issues") or [])
        lines = [
            f"{plat_icon} <b>SOCIAL AUDIT {html.escape(plat)} — {html.escape(artist)}</b>",
            f"🏷️ {badge} | SEO: <b>{cur.get('seo_score', 0)}/100</b>",
        ]
        if due_line:
            lines.append(due_line)
        if issues_txt:
            lines.append(f"⚠️ <b>Problemi:</b> {html.escape(_clip(issues_txt, 180))}")
        lines.extend([
            "",
            f"<b>Prima:</b> <i>{html.escape(_clip(cur.get('text', ''), 220))}</i>",
            "",
            f"<b>➡️ Dopo (SMM SEO):</b>",
            f"<code>{html.escape(prop.get('new_caption', '')[:900])}</code>",
            "",
            f"<i>Perché:</i> {html.escape(_clip(prop.get('rationale', ''), 240))}",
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
    ok_label = "✅ OK Applica su Buffer" if p.get("kind") == "scheduled_fix" else "✅ OK Invia Copy"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": build_social_card_html(p),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": {
            "inline_keyboard": [[
                {"text": ok_label, "callback_data": f"social_ok:{p['id']}"},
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
    history = load_json(HISTORY_FILE, [])

    gc = cleanup_social_proposals(proposals)
    if any(gc.values()):
        print(f"[SocialAudit GC] {gc}")

    tok_spim = os.environ.get("BUFFER_API_TOKEN", "").strip()
    tok_itphonk = os.environ.get("BUFFER_API_ITPHONK", "").strip()

    accounts = [
        ("itphonk", "ItPhonk", tok_itphonk),
        ("spim", "spim ai project", tok_spim),
    ]

    existing_post_ids = {
        str(p.get("post_id") or "")
        for p in proposals
        if p.get("post_id") and p.get("status") in ("pending", "approved", "applied", "approved_copy_sent")
    }

    batch_id = f"sa{int(time.time())}"
    created = []

    for ch_key, artist, token in accounts:
        if not token:
            print(f"[SocialAudit] Token Buffer mancante per {artist}, salto.")
            continue

        nb.BUFFER_API_TOKEN = token
        try:
            channels = nb.get_buffer_channels()
        except Exception as e:
            print(f"[!] Errore lettura canali Buffer per {artist}: {e}")
            continue

        target_channels = [
            c for c in channels if str(c.get("service", "")).lower() in ("instagram", "tiktok")
        ]
        ch_created = 0

        recent_titles = [
            str(h.get("title", ""))
            for h in reversed(history)
            if isinstance(h, dict)
            and h.get("title")
            and ((ch_key == "itphonk") == ("itphonk" in str(h.get("channel", "")).lower()))
        ][:6]

        for ch in target_channels:
            plat = str(ch.get("service", "")).lower()
            org_id = ch.get("organizationId", "")
            buf_ch_id = ch["id"]

            # 1) Controllo post PROGRAMMATI (modificabili automaticamente via Buffer updatePost)
            scheduled_posts = fetch_buffer_posts(org_id, buf_ch_id, "scheduled", limit=15)
            for post in scheduled_posts:
                if ch_created >= MAX_PROPOSALS_PER_CHANNEL:
                    break
                if post["post_id"] in existing_post_ids:
                    continue
                sc, issues = social_seo_health_score(post["text"], plat)
                if sc >= 85:
                    continue
                try:
                    prop = generate_caption_proposal(artist, ch_key, plat, post, issues, "scheduled_fix", prompts_cfg)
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
                    send_telegram_card(rec)
                    proposals.append(rec)
                    created.append(rec)
                    existing_post_ids.add(post["post_id"])
                    ch_created += 1
                    save_json(PROPOSALS_FILE, proposals)
                except Exception as e:
                    print(f"[!] Errore proposta scheduled {post['post_id']}: {e}")

            # 2) Controllo post PUBBLICATI (se c'è ancora budget, propone 1 rilancio con copy SEO fresco)
            if ch_created < MAX_PROPOSALS_PER_CHANNEL:
                sent_posts = fetch_buffer_posts(org_id, buf_ch_id, "sent", limit=15)
                weak_sent = []
                for post in sent_posts:
                    if post["post_id"] in existing_post_ids:
                        continue
                    sc, issues = social_seo_health_score(post["text"], plat)
                    if sc < 70:
                        weak_sent.append((sc, issues, post))
                weak_sent.sort(key=lambda x: x[0])
                if weak_sent:
                    sc, issues, post = weak_sent[0]
                    try:
                        prop = generate_caption_proposal(artist, ch_key, plat, post, issues, "sent_relaunch", prompts_cfg)
                        pid = f"{batch_id}_{ch_key[:3]}_{plat[:2]}_r{len(created) + 1}"
                        rec = {
                            "id": pid,
                            "kind": "sent_relaunch",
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
                        send_telegram_card(rec)
                        proposals.append(rec)
                        created.append(rec)
                        existing_post_ids.add(post["post_id"])
                        ch_created += 1
                        save_json(PROPOSALS_FILE, proposals)
                    except Exception as e:
                        print(f"[!] Errore proposta relaunch {post['post_id']}: {e}")

            # 3) Controllo mensile Bio SEO profilo (ogni 30 giorni)
            has_recent_bio = any(
                p.get("kind") == "bio_seo"
                and p.get("channel") == ch_key
                and p.get("platform") == plat
                and (
                    p.get("status") in ("pending", "approved")
                    or days_since(p.get("created_at", "")) < BIO_COOLDOWN_DAYS
                )
                for p in proposals
            )
            if not has_recent_bio:
                try:
                    bio_prop = generate_bio_proposal(artist, ch_key, plat, recent_titles)
                    pid = f"{batch_id}_bio_{ch_key[:3]}_{plat[:2]}"
                    rec = {
                        "id": pid,
                        "kind": "bio_seo",
                        "batch_id": batch_id,
                        "channel": ch_key,
                        "artist": artist,
                        "platform": plat,
                        "buffer_channel_id": buf_ch_id,
                        "post_id": "",
                        "status": "pending",
                        "created_at": datetime.now(timezone.utc).isoformat(),
                        "current": {"seo_score": 0, "issues": ["Aggiornamento mensile Bio SEO"]},
                        "proposed": bio_prop.model_dump(),
                    }
                    send_telegram_card(rec)
                    proposals.append(rec)
                    created.append(rec)
                    save_json(PROPOSALS_FILE, proposals)
                except Exception as e:
                    print(f"[!] Errore proposta Bio SEO {ch_key}/{plat}: {e}")

    save_json(PROPOSALS_FILE, proposals)
    print(f"[SocialAudit] Completato: generate {len(created)} proposte.")


if __name__ == "__main__":
    main()
