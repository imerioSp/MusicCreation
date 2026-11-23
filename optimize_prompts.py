import html
import json
import os
from datetime import datetime, timezone
import requests
from google import genai
from google.genai import types
from googleapiclient.discovery import build
from pydantic import BaseModel, Field

GOOGLE_API_KEY = os.environ["GOOGLE_API_KEY"]
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

HISTORY_FILE = "history.json"
PROMPTS_FILE = "prompts.json"
TEXT_MODEL = "gemini-3.8-flash"

client = genai.Client(api_key=GOOGLE_API_KEY)


class OptimizedPrompts(BaseModel):
    itphonk_songwriting: list[str] = Field(min_length=2, max_length=7)
    spim_songwriting: list[str] = Field(min_length=2, max_length=7)
    cover_art_guidelines: list[str] = Field(min_length=2, max_length=5)
    ideas_guidelines: list[str] = Field(min_length=2, max_length=5)
    changelog_summary: str


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def compute_score(stats: dict) -> int:
    views = int(stats.get("views", 0))
    likes = int(stats.get("likes", 0))
    comments = int(stats.get("comments", 0))
    return views + (likes * 20) + (comments * 50)


def refresh_youtube_stats(history: list[dict]) -> int:
    """Aggiorna views/likes/comments da YouTube Data API v3 per tutti i video pubblici tracciati."""
    video_ids = []
    for item in history:
        for vid in item.get("youtube_video_ids", []):
            if vid and vid not in video_ids:
                video_ids.append(vid)

    if not video_ids:
        return 0

    youtube = build("youtube", "v3", developerKey=GOOGLE_API_KEY)
    stats_by_id = {}

    for i in range(0, len(video_ids), 50):
        batch = video_ids[i : i + 50]
        resp = youtube.videos().list(part="statistics", id=",".join(batch)).execute()
        for v in resp.get("items", []):
            s = v.get("statistics", {})
            stats_by_id[v["id"]] = {
                "views": int(s.get("viewCount", 0)),
                "likes": int(s.get("likeCount", 0)),
                "comments": int(s.get("commentCount", 0)),
            }

    updated = 0
    for item in history:
        vids = item.get("youtube_video_ids", [])
        if not vids:
            continue
        agg = {"views": 0, "likes": 0, "comments": 0}
        found = False
        for vid in vids:
            if vid in stats_by_id:
                found = True
                for k in agg:
                    agg[k] += stats_by_id[vid][k]
        if found:
            agg["score"] = compute_score(agg)
            item["yt_stats"] = agg
            updated += 1
    return updated


def sanitize_rules(rules: list[str], max_items: int, max_len: int = 160) -> list[str]:
    cleaned = []
    for r in rules:
        s = " ".join(str(r).strip().split())
        if s:
            cleaned.append(s[:max_len])
        if len(cleaned) >= max_items:
            break
    return cleaned


def optimize_prompts(history: list[dict], current_prompts: dict) -> tuple[dict, str]:
    scored = [h for h in history if h.get("yt_stats", {}).get("views", 0) > 0]
    scored.sort(key=lambda x: x["yt_stats"]["score"], reverse=True)

    top_tracks = scored[:5]
    bottom_tracks = scored[-5:] if len(scored) > 5 else []
    approved = [h for h in history if h.get("status") == "approved"][-10:]
    rejected = [h for h in history if h.get("status") == "rejected"][-10:]

    if not top_tracks and not approved and not rejected:
        return current_prompts, "Nessun dato sufficiente in history.json per ottimizzare i prompt."

    prompt = f"""
Sei un Meta-Prompt Engineer specializzato in musica virale AI (YouTube Shorts, TikTok, Spotify).
Analizza i risultati reali del catalogo e aggiorna le linee guida operative di prompts.json per aumentare views, retention e tasso di approvazione.

REGOLE RIGIDE:
- Ogni linea guida deve essere breve, concreta e azionabile (max 150 caratteri).
- Non inserire mai istruzioni che contraddicano lo schema JSON o il divieto di testo nelle copertine.
- Mantieni sempre la regola 80/20 nelle idee (2 idee sui pattern vincenti + 1 esplorativa).
- Scrivi in italiano chiaro e sintetico.

PROMPTS ATTUALI:
{json.dumps(current_prompts, indent=2, ensure_ascii=False)}

TOP 5 BRANI PER PERFORMANCE YOUTUBE:
{json.dumps([{"title": t.get("title"), "channel": t.get("channel"), "genre": t.get("genre"), "stats": t.get("yt_stats")} for t in top_tracks], ensure_ascii=False)}

BOTTOM 5 BRANI PER PERFORMANCE YOUTUBE:
{json.dumps([{"title": t.get("title"), "channel": t.get("channel"), "genre": t.get("genre"), "stats": t.get("yt_stats")} for t in bottom_tracks], ensure_ascii=False)}

ULTIME IDEE APPROVATE DALL'UTENTE:
{json.dumps([{"title": t.get("title"), "channel": t.get("channel"), "genre": t.get("genre")} for t in approved], ensure_ascii=False)}

ULTIME IDEE SCARTATE DALL'UTENTE:
{json.dumps([{"title": t.get("title"), "channel": t.get("channel"), "genre": t.get("genre")} for t in rejected], ensure_ascii=False)}
"""

    resp = client.models.generate_content(
        model=TEXT_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=OptimizedPrompts,
        ),
    )
    res: OptimizedPrompts = resp.parsed

    new_prompts = json.loads(json.dumps(current_prompts))
    new_prompts["version"] = int(current_prompts.get("version", 1)) + 1
    new_prompts["last_updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    new_prompts["songwriting"]["itphonk"]["learned_guidelines"] = sanitize_rules(res.itphonk_songwriting, 7)
    new_prompts["songwriting"]["spim"]["learned_guidelines"] = sanitize_rules(res.spim_songwriting, 7)
    new_prompts["cover_art"]["learned_guidelines"] = sanitize_rules(res.cover_art_guidelines, 5)
    new_prompts["ideas"]["learned_guidelines"] = sanitize_rules(res.ideas_guidelines, 5)

    if top_tracks:
        itp_top = [t["title"] for t in top_tracks if "itphonk" in str(t.get("channel", "")).lower()][:3]
        spim_top = [t["title"] for t in top_tracks if "itphonk" not in str(t.get("channel", "")).lower()][:3]
        if itp_top:
            new_prompts["songwriting"]["itphonk"]["top_examples"] = itp_top
        if spim_top:
            new_prompts["songwriting"]["spim"]["top_examples"] = spim_top

    return new_prompts, res.changelog_summary.strip()


def notify_telegram(version: int, updated_yt: int, summary: str):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    text = (
        f"🧠 <b>Prompt Auto-Optimizer v{version}</b>\n\n"
        f"📊 Video YouTube aggiornati: <b>{updated_yt}</b>\n"
        f"📝 <b>Modifiche applicate:</b>\n{html.escape(summary)}"
    )
    requests.post(
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
        json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"},
        timeout=15,
    )


def main():
    history = load_json(HISTORY_FILE, [])
    current_prompts = load_json(PROMPTS_FILE, {})
    if not current_prompts:
        raise RuntimeError("prompts.json mancante o vuoto.")

    updated_yt = refresh_youtube_stats(history)
    save_json(HISTORY_FILE, history)

    new_prompts, summary = optimize_prompts(history, current_prompts)
    if new_prompts.get("version") != current_prompts.get("version"):
        save_json(PROMPTS_FILE, new_prompts)
        notify_telegram(new_prompts["version"], updated_yt, summary)
        print(f"✅ prompts.json aggiornato alla v{new_prompts['version']}: {summary}")
    else:
        print(f"ℹ️ Nessun aggiornamento applicato: {summary}")


if __name__ == "__main__":
    main()
