import html
import io
import json
import os
import re
import time
from datetime import datetime, timezone
from typing import List, Optional

import requests
from PIL import Image
from google import genai
from google.genai import types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from pydantic import BaseModel, Field

GOOGLE_API_KEY = os.environ["GOOGLE_API_KEY"]
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

TEXT_MODEL = "gemini-3.8-flash"
IMAGE_MODEL = "gemini-3.1-flash-lite-image"

PROPOSALS_FILE = "yt_audit_proposals.json"
HISTORY_FILE = "yt_audit_history.json"
PROMPTS_FILE = "yt_audit_prompts.json"
PREVIEWS_DIR = "yt_audit_previews"

MAX_PROPOSALS_PER_CHANNEL = int(os.environ.get("MAX_PROPOSALS_PER_CHANNEL", "2"))
COOLDOWN_DAYS = int(os.environ.get("AUDIT_COOLDOWN_DAYS", "21"))
EVAL_WINDOW_DAYS = int(os.environ.get("AUDIT_EVAL_DAYS", "14"))

client = genai.Client(api_key=GOOGLE_API_KEY)


class VideoOptimizationProposal(BaseModel):
    rationale: str = Field(description="Spiegazione sintetica in italiano del perche queste modifiche aumenteranno CTR/views.")
    new_title: str = Field(description="Titolo SEO ottimizzato (max 100 caratteri).")
    new_description: str = Field(description="Descrizione completa ottimizzata comprensiva di 3-5 hashtag finali.")
    new_tags: List[str] = Field(description="Lista di 8-15 tag YouTube pertinenti (senza #).")
    new_hashtags: List[str] = Field(description="3-5 hashtag principali inclusi nella descrizione (senza #).")
    category_id: str = Field(default="10", description="ID categoria YouTube, 10 = Music.")
    default_language: Optional[str] = Field(default=None, description="Codice ISO lingua titolo/descrizione (es. it, cs, en).")
    default_audio_language: Optional[str] = Field(default=None, description="Codice ISO lingua audio (es. it, cs, en).")
    suggest_new_thumbnail: bool = Field(description="True solo se video 16:9 (non Short) e la copertina va migliorata.")
    thumbnail_prompt: str = Field(default="", description="Prompt dettagliato in inglese 16:9 no-text se suggest_new_thumbnail=True.")


class MetaPromptUpdate(BaseModel):
    itphonk: List[str] = Field(description="Max 7 regole operative brevi (<160 char) per ottimizzare video ItPhonk.")
    spim: List[str] = Field(description="Max 7 regole operative brevi (<160 char) per ottimizzare video spim ai project.")
    thumbnails: List[str] = Field(description="Max 5 regole operative brevi (<160 char) per le copertine 16:9.")
    change_summary: str = Field(description="Riassunto in 2 righe in italiano di cosa ha imparato il sistema.")


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def get_youtube_service(channel_key):
    token_env = "YT_REFRESH_TOKEN_ITPHONK" if channel_key == "itphonk" else "YT_REFRESH_TOKEN_SPIM"
    client_id = os.environ.get("YT_CLIENT_ID")
    client_secret = os.environ.get("YT_CLIENT_SECRET")
    refresh_token = os.environ.get(token_env)
    if not all([client_id, client_secret, refresh_token]):
        print(f"[!] Credenziali mancanti per {channel_key} ({token_env}).")
        return None
    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=["https://www.googleapis.com/auth/youtube"],
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def parse_iso_duration_seconds(iso_dur):
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso_dur or "")
    if not m:
        return 0
    h, mn, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mn * 60 + s


def days_since(iso_str):
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return max(1.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0)
    except Exception:
        return 30.0


def fetch_full_catalog(youtube, channel_key):
    ch_resp = youtube.channels().list(part="contentDetails,snippet", mine=True).execute()
    items = ch_resp.get("items", [])
    if not items:
        return []
    uploads_id = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]

    video_ids = []
    next_page = None
    while True:
        pl_resp = youtube.playlistItems().list(
            part="contentDetails",
            playlistId=uploads_id,
            maxResults=50,
            pageToken=next_page,
        ).execute()
        for it in pl_resp.get("items", []):
            video_ids.append(it["contentDetails"]["videoId"])
        next_page = pl_resp.get("nextPageToken")
        if not next_page:
            break

    videos = []
    for i in range(0, len(video_ids), 50):
        batch = video_ids[i : i + 50]
        v_resp = youtube.videos().list(
            part="snippet,contentDetails,status,statistics",
            id=",".join(batch),
        ).execute()
        for v in v_resp.get("items", []):
            snip = v.get("snippet", {})
            stat = v.get("statistics", {})
            status = v.get("status", {})
            dur_s = parse_iso_duration_seconds(v.get("contentDetails", {}).get("duration", ""))
            title = snip.get("title", "")
            desc = snip.get("description", "")
            is_short = dur_s <= 60 or "#shorts" in title.lower() or "#shorts" in desc.lower()
            views = int(stat.get("viewCount", 0))
            likes = int(stat.get("likeCount", 0))
            comments = int(stat.get("commentCount", 0))
            age_days = days_since(snip.get("publishedAt", ""))
            videos.append({
                "channel": channel_key,
                "video_id": v["id"],
                "title": title,
                "description": desc,
                "tags": snip.get("tags", []),
                "category_id": snip.get("categoryId", "10"),
                "default_language": snip.get("defaultLanguage"),
                "default_audio_language": snip.get("defaultAudioLanguage"),
                "published_at": snip.get("publishedAt", ""),
                "privacy_status": status.get("privacyStatus", "public"),
                "made_for_kids": status.get("selfDeclaredMadeForKids", False),
                "embeddable": status.get("embeddable", True),
                "duration_s": dur_s,
                "is_short": is_short,
                "views": views,
                "likes": likes,
                "comments": comments,
                "views_per_day": round(views / age_days, 2),
                "engagement_rate": round((likes + comments * 5) / max(views, 1), 4),
            })
    return videos


def sanitize_rules(rules, max_items=7, max_len=160):
    cleaned = []
    for r in rules or []:
        s = re.sub(r"\s+", " ", str(r).strip())
        if s:
            cleaned.append(s[:max_len])
    return cleaned[:max_items]


def evaluate_and_self_optimize(catalog_by_id, history, proposals, prompts_cfg):
    updated_evals = 0
    for rec in history:
        if rec.get("evaluated"):
            continue
        if days_since(rec.get("applied_at", "")) < EVAL_WINDOW_DAYS:
            continue
        vid = catalog_by_id.get(rec["video_id"])
        if not vid:
            continue
        before_vpd = max(0.01, float(rec.get("views_per_day_before", 0.01)))
        after_vpd = vid["views_per_day"]
        rec["views_after"] = vid["views"]
        rec["views_per_day_after"] = after_vpd
        rec["delta_vpd_pct"] = round(((after_vpd - before_vpd) / before_vpd) * 100.0, 1)
        rec["evaluated"] = True
        updated_evals += 1

    evaluated = [h for h in history if h.get("evaluated")]
    rejected = [p for p in proposals if p.get("status") == "rejected"][-15:]
    approved = [p for p in proposals if str(p.get("status", "")).startswith("applied")][-15:]

    cur_ver = prompts_cfg.get("version", 1)
    cur_evals = [h for h in evaluated if h.get("prompt_version") == cur_ver]
    prev_evals = [h for h in evaluated if h.get("prompt_version") == cur_ver - 1]
    if len(cur_evals) >= 3 and len(prev_evals) >= 3 and prompts_cfg.get("previous_snapshot"):
        avg_cur = sum(h["delta_vpd_pct"] for h in cur_evals) / len(cur_evals)
        avg_prev = sum(h["delta_vpd_pct"] for h in prev_evals) / len(prev_evals)
        if avg_cur < avg_prev - 10.0:
            snap = prompts_cfg["previous_snapshot"]
            prompts_cfg["guidelines"] = snap["guidelines"]
            prompts_cfg["version"] = cur_ver + 1
            prompts_cfg["last_updated"] = datetime.now(timezone.utc).isoformat()
            return f"⏪ Rollback automatico prompt audit (v{cur_ver} media {avg_cur:+.1f}% vs precedente {avg_prev:+.1f}%)."

    if updated_evals == 0 and (len(approved) + len(rejected)) < 4:
        return None

    wins = sorted(evaluated, key=lambda x: x.get("delta_vpd_pct", 0), reverse=True)[:5]
    losses = sorted(evaluated, key=lambda x: x.get("delta_vpd_pct", 0))[:5]

    meta_prompt = f"""
Sei un Meta-Ottimizzatore SEO YouTube per i canali "spim ai project" e "ItPhonk".
Analizza gli esiti reali (delta views/giorno a 14gg) e i feedback dell'utente (approvati vs scartati) per migliorare le linee guida di ottimizzazione.

LINEE GUIDA ATTUALI:
{json.dumps(prompts_cfg['guidelines'], ensure_ascii=False)}

OTTIMIZZAZIONI VINCENTI:
{json.dumps(wins, ensure_ascii=False)}

OTTIMIZZAZIONI PERDENTI:
{json.dumps(losses, ensure_ascii=False)}

PROPOSTE APPROVATE:
{json.dumps([{'ch': p['channel'], 'title': p['proposed']['new_title'], 'mode': p['status']} for p in approved], ensure_ascii=False)}

PROPOSTE SCARTATE (evita questo stile):
{json.dumps([{'ch': p['channel'], 'title': p['proposed']['new_title'], 'why': p['proposed']['rationale']} for p in rejected], ensure_ascii=False)}

Aggiorna le linee guida mantenendole concrete, brevi (<160 caratteri) e orientate al CTR e alla ricerca organica.
"""
    resp = client.models.generate_content(
        model=TEXT_MODEL,
        contents=meta_prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=MetaPromptUpdate,
        ),
    )
    upd = MetaPromptUpdate.model_validate_json(resp.text)
    prompts_cfg["previous_snapshot"] = {
        "version": cur_ver,
        "guidelines": prompts_cfg["guidelines"],
    }
    prompts_cfg["version"] = cur_ver + 1
    prompts_cfg["last_updated"] = datetime.now(timezone.utc).isoformat()
    prompts_cfg["guidelines"] = {
        "itphonk": sanitize_rules(upd.itphonk, 7, 160),
        "spim": sanitize_rules(upd.spim, 7, 160),
        "thumbnails": sanitize_rules(upd.thumbnails, 5, 160),
    }
    return f"🧠 Audit Prompt aggiornato a v{prompts_cfg['version']}: {upd.change_summary}"


def opportunity_score(v):
    if v["privacy_status"] != "public":
        return -1
    score = 0.0
    if len(v["tags"]) < 5:
        score += 30
    if len(v["description"]) < 120:
        score += 25
    if "#" not in v["description"]:
        score += 15
    if v["category_id"] != "10":
        score += 20
    if not v["default_language"] or not v["default_audio_language"]:
        score += 15
    if len(v["title"]) < 20 or len(v["title"]) > 85:
        score += 10
    if 100 <= v["views"] <= 50000:
        score += 15
    if not v["is_short"]:
        score += 10
    return score


def generate_proposal_for_video(v, prompts_cfg):
    ch_rules = prompts_cfg["guidelines"].get(v["channel"], [])
    thumb_rules = prompts_cfg["guidelines"].get("thumbnails", [])

    prompt = f"""
Sei un YouTube Growth Strategist specializzato nei canali musicali AI "spim ai project" (traduzioni multilingua AI, dance/meme) e "ItPhonk" (Brazilian Funk, Italian Phonk, Drift Phonk).

LINEE GUIDA APPRESE PER QUESTO CANALE:
{json.dumps(ch_rules, ensure_ascii=False)}

LINEE GUIDA COPERTINE:
{json.dumps(thumb_rules, ensure_ascii=False)}

DATI ATTUALI DEL VIDEO:
- Canale: {v['channel']}
- Tipo: {'YouTube Short (NON proporre nuova copertina: suggest_new_thumbnail=false)' if v['is_short'] else 'Video 16:9 standard'}
- Titolo attuale: {v['title']}
- Descrizione attuale: {v['description'][:1500]}
- Tag attuali: {v['tags']}
- Categoria: {v['category_id']} | Lingua titolo: {v['default_language']} | Lingua audio: {v['default_audio_language']}
- Views: {v['views']} ({v['views_per_day']}/giorno) | Like: {v['likes']} | Engagement: {v['engagement_rate']}

Proponi miglioramenti concreti e ad alto impatto senza snaturare l'identita del brano.
Preserva eventuali link Spotify o crediti gia presenti nella descrizione attuale.
"""
    resp = client.models.generate_content(
        model=TEXT_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=VideoOptimizationProposal,
        ),
    )
    prop = VideoOptimizationProposal.model_validate_json(resp.text)
    if v["is_short"]:
        prop.suggest_new_thumbnail = False
        prop.thumbnail_prompt = ""
    return prop


def generate_preview_thumbnail(prompt_text, proposal_id):
    os.makedirs(PREVIEWS_DIR, exist_ok=True)
    try:
        res = client.models.generate_content(
            model=IMAGE_MODEL,
            contents=f"Generate a 16:9 YouTube thumbnail (high contrast, no text inside image): {prompt_text}",
        )
        for part in res.candidates[0].content.parts:
            if part.inline_data:
                img = Image.open(io.BytesIO(part.inline_data.data)).convert("RGB")
                img = img.resize((1280, 720), Image.Resampling.LANCZOS)
                out_path = os.path.join(PREVIEWS_DIR, f"{proposal_id}.jpg")
                img.save(out_path, "JPEG", quality=88, optimize=True)
                return out_path
    except Exception as e:
        print(f"[!] Errore generazione anteprima copertina per {proposal_id}: {e}")
    return None


def tg_post(method, payload=None, files=None, data=None):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{method}"
    r = requests.post(url, json=payload, files=files, data=data, timeout=25)
    r.raise_for_status()
    return r.json()


def send_proposal_card(p):
    cur = p["current"]
    new = p["proposed"]
    vid_url = f"https://youtu.be/{p['video_id']}"
    ch_badge = "🔥 ItPhonk" if p["channel"] == "itphonk" else "🎵 spim ai project"
    kind = "Short" if cur["is_short"] else "Video 16:9"

    text = (
        f"{ch_badge} | <b>{kind}</b>\n"
        f"🔗 {vid_url}\n"
        f"📊 {cur['views']} views ({cur['views_per_day']}/gg)\n\n"
        f"<b>Titolo attuale:</b> {html.escape(cur['title'])}\n"
        f"<b>Nuovo titolo:</b> {html.escape(new['new_title'])}\n\n"
        f"<b>Tag ({len(new['new_tags'])}):</b> {html.escape(', '.join(new['new_tags'][:8]))}\n"
        f"<b>Hashtag:</b> {html.escape(' '.join('#' + h.lstrip('#') for h in new['new_hashtags']))}\n"
        f"<b>Config:</b> cat={html.escape(str(new['category_id']))} | lang={html.escape(str(new['default_language']))}/{html.escape(str(new['default_audio_language']))}\n\n"
        f"<i>Perché:</i> {html.escape(new['rationale'])}"
    )

    buttons = [
        [
            {"text": "✅ Applica Tutto", "callback_data": f"ytaudit_all:{p['id']}"},
            {"text": "📝 Solo SEO/Config", "callback_data": f"ytaudit_meta:{p['id']}"},
        ]
    ]
    second_row = []
    if p.get("preview_thumb_path"):
        second_row.append({"text": "🖼️ Solo Cover", "callback_data": f"ytaudit_thumb:{p['id']}"})
    second_row.append({"text": "❌ Scarta", "callback_data": f"ytaudit_reject:{p['id']}"})
    buttons.append(second_row)
    markup = {"inline_keyboard": buttons}

    if p.get("preview_thumb_path") and os.path.exists(p["preview_thumb_path"]):
        with open(p["preview_thumb_path"], "rb") as f:
            tg_post(
                "sendPhoto",
                files={"photo": f},
                data={
                    "chat_id": TELEGRAM_CHAT_ID,
                    "caption": text[:1020],
                    "parse_mode": "HTML",
                    "reply_markup": json.dumps(markup),
                },
            )
    else:
        tg_post(
            "sendMessage",
            payload={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": text[:4000],
                "parse_mode": "HTML",
                "reply_markup": markup,
                "disable_web_page_preview": True,
            },
        )


def main():
    proposals = load_json(PROPOSALS_FILE, [])
    history = load_json(HISTORY_FILE, [])
    prompts_cfg = load_json(PROMPTS_FILE, {"version": 1, "guidelines": {}})

    full_catalog = []
    for ch in ("itphonk", "spim"):
        yt = get_youtube_service(ch)
        if not yt:
            continue
        vids = fetch_full_catalog(yt, ch)
        print(f"[Info] Scansionati {len(vids)} video su {ch}.")
        full_catalog.extend(vids)

    catalog_by_id = {v["video_id"]: v for v in full_catalog}

    meta_msg = evaluate_and_self_optimize(catalog_by_id, history, proposals, prompts_cfg)
    if meta_msg:
        tg_post("sendMessage", payload={"chat_id": TELEGRAM_CHAT_ID, "text": meta_msg})

    recent_ids = {
        h["video_id"] for h in history if days_since(h.get("applied_at", "")) < COOLDOWN_DAYS
    }
    pending_ids = {p["video_id"] for p in proposals if p.get("status") == "pending"}

    batch_id = f"b{int(time.time())}"
    created = []

    for ch in ("itphonk", "spim"):
        candidates = [
            v for v in full_catalog
            if v["channel"] == ch
            and v["video_id"] not in recent_ids
            and v["video_id"] not in pending_ids
        ]
        candidates.sort(key=opportunity_score, reverse=True)
        for v in candidates[:MAX_PROPOSALS_PER_CHANNEL]:
            if opportunity_score(v) <= 0:
                continue
            prop = generate_proposal_for_video(v, prompts_cfg)
            pid = f"{batch_id}_{v['video_id']}"
            thumb_path = None
            if prop.suggest_new_thumbnail and prop.thumbnail_prompt:
                thumb_path = generate_preview_thumbnail(prop.thumbnail_prompt, pid)

            record = {
                "id": pid,
                "batch_id": batch_id,
                "channel": ch,
                "video_id": v["video_id"],
                "status": "pending",
                "prompt_version": prompts_cfg.get("version", 1),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "preview_thumb_path": thumb_path,
                "current": v,
                "proposed": prop.model_dump(),
            }
            send_proposal_card(record)
            proposals.append(record)
            created.append(record)

    if created:
        tg_post(
            "sendMessage",
            payload={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": (
                    f"📋 <b>Audit settimanale YouTube completato</b>\n"
                    f"Proposte pronte: <b>{len(created)}</b> (su {len(full_catalog)} video analizzati).\n"
                    f"Puoi approvarle singolarmente sopra oppure agire in blocco qui sotto:"
                ),
                "parse_mode": "HTML",
                "reply_markup": {
                    "inline_keyboard": [[
                        {"text": f"🚀 Approva TUTTE ({len(created)})", "callback_data": f"ytaudit_batch_all:{batch_id}"},
                        {"text": "🗑️ Scarta TUTTE", "callback_data": f"ytaudit_batch_reject:{batch_id}"},
                    ]]
                },
            },
        )

    save_json(PROPOSALS_FILE, proposals)
    save_json(HISTORY_FILE, history)
    save_json(PROMPTS_FILE, prompts_cfg)


if __name__ == "__main__":
    main()
