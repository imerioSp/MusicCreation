import time
import html
import json
import os
from datetime import datetime, timezone
import requests
from usage_tracker import RunUsageTracker
from google import genai
from google.genai import types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from pydantic import BaseModel, Field

GOOGLE_API_KEY = os.environ["GOOGLE_API_KEY"]
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
FORCE_OPTIMIZE = os.environ.get("FORCE_OPTIMIZE", "0").strip() == "1"

HISTORY_FILE = "history.json"
PROMPTS_FILE = "prompts.json"
TEXT_MODEL = "gemini-3.8-flash"

client = genai.Client(api_key=GOOGLE_API_KEY)
_USAGE = RunUsageTracker("optimize_prompts.py")


class OptimizedPrompts(BaseModel):
    itphonk_songwriting: list[str] = Field(min_length=2, max_length=7)
    spim_songwriting: list[str] = Field(min_length=2, max_length=7)
    traduzioni_songwriting: list[str] = Field(min_length=2, max_length=7)
    cover_art_guidelines: list[str] = Field(min_length=2, max_length=5)
    ideas_guidelines: list[str] = Field(min_length=2, max_length=5)
    changelog_summary: str



def _call_with_retry(fn, retries=3, delays=(5, 15, 30)):
    last_err = None
    for attempt in range(retries):
        try:
            return fn()
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(delays[min(attempt, len(delays) - 1)])
    raise RuntimeError(f"Chiamata API fallita dopo {retries} tentativi: {last_err}") from last_err


def compact_history(history: list[dict], max_age_days: int = 45) -> int:
    """Rimuove prompt e summary dai record 'rejected' piu vecchi di max_age_days per evitare il limite 1MB di GitHub."""
    cutoff = time.time() - (max_age_days * 86400)
    compacted = 0
    for item in history:
        if item.get("status") != "rejected":
            continue
        raw_id = str(item.get("id", ""))
        ts_part = raw_id.split("_")[0]
        if ts_part.isdigit() and int(ts_part) < cutoff:
            if "prompt" in item or "summary" in item:
                item.pop("prompt", None)
                item.pop("summary", None)
                compacted += 1
    return compacted


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def compute_normalized_score(stats: dict, days_online: float = 1.0) -> float:
    """Calcola uno score normalizzato basato su views/giorno e tasso di engagement."""
    views = int(stats.get("views", 0))
    likes = int(stats.get("likes", 0))
    comments = int(stats.get("comments", 0))
    safe_days = max(1.0, float(days_online))
    views_per_day = views / safe_days
    engagement_rate = ((likes + comments * 5) / views) if views > 0 else 0.0
    # Premia la velocita di crescita ponderata per l'engagement reale
    return round(views_per_day * (1.0 + min(engagement_rate * 10.0, 3.0)), 2)


def _build_youtube_read_client():
    """Usa OAuth YouTube se configurato (evita 403 su AI Studio key), altrimenti fallback su GOOGLE_API_KEY."""
    cid = os.environ.get("YT_CLIENT_ID", "").strip()
    csec = os.environ.get("YT_CLIENT_SECRET", "").strip()
    rt = (
        os.environ.get("YT_REFRESH_TOKEN_SPIM", "").strip()
        or os.environ.get("YT_REFRESH_TOKEN_ITPHONK", "").strip()
    )
    if cid and csec and rt:
        creds = Credentials(
            token=None,
            refresh_token=rt,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=cid,
            client_secret=csec,
            scopes=["https://www.googleapis.com/auth/youtube", "https://www.googleapis.com/auth/youtube.force-ssl"],
        )
        return build("youtube", "v3", credentials=creds, cache_discovery=False)
    return build("youtube", "v3", developerKey=GOOGLE_API_KEY, cache_discovery=False)


def refresh_youtube_stats(history: list[dict]) -> int:
    """Aggiorna views/likes/comments e views/giorno da YouTube Data API v3."""
    video_ids = []
    for item in history:
        for vid in item.get("youtube_video_ids", []):
            if vid and vid not in video_ids:
                video_ids.append(vid)

    if not video_ids:
        return 0

    youtube = _build_youtube_read_client()
    now = datetime.now(timezone.utc)
    stats_by_id = {}

    for i in range(0, len(video_ids), 50):
        batch = video_ids[i : i + 50]
        resp = youtube.videos().list(part="statistics,snippet", id=",".join(batch)).execute()
        for v in resp.get("items", []):
            s = v.get("statistics", {})
            pub_str = v.get("snippet", {}).get("publishedAt", "")
            days_online = 1.0
            if pub_str:
                try:
                    pub_dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
                    days_online = max(1.0, (now - pub_dt).total_seconds() / 86400.0)
                except ValueError:
                    days_online = 1.0
            raw = {
                "views": int(s.get("viewCount", 0)),
                "likes": int(s.get("likeCount", 0)),
                "comments": int(s.get("commentCount", 0)),
            }
            raw["days_online"] = round(days_online, 1)
            raw["score"] = compute_normalized_score(raw, days_online)
            if pub_str:
                raw["published_at"] = pub_str
            stats_by_id[v["id"]] = raw

    updated = 0
    for item in history:
        vids = item.get("youtube_video_ids", [])
        if not vids:
            continue
        agg = {"views": 0, "likes": 0, "comments": 0, "score": 0.0}
        found = False
        for vid in vids:
            if vid in stats_by_id:
                found = True
                agg["views"] += stats_by_id[vid]["views"]
                agg["likes"] += stats_by_id[vid]["likes"]
                agg["comments"] += stats_by_id[vid]["comments"]
                agg["score"] = round(agg["score"] + stats_by_id[vid]["score"], 2)
                if stats_by_id[vid].get("published_at") and not agg.get("published_at"):
                    agg["published_at"] = stats_by_id[vid]["published_at"]
        if found:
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


def check_rollback(history: list[dict], current_prompts: dict) -> tuple[bool, str]:
    """Verifica se la versione corrente sta performando peggio della precedente (<70%)."""
    cur_ver = int(current_prompts.get("version", 1))
    prev_snap = current_prompts.get("previous_snapshot")
    if cur_ver <= 1 or not prev_snap:
        return False, ""

    cur_scores = [
        h["yt_stats"]["score"]
        for h in history
        if h.get("prompt_version") == cur_ver and h.get("yt_stats", {}).get("views", 0) > 0
    ]
    prev_scores = [
        h["yt_stats"]["score"]
        for h in history
        if h.get("prompt_version") == int(prev_snap.get("version", cur_ver - 1)) and h.get("yt_stats", {}).get("views", 0) > 0
    ]

    if len(cur_scores) >= 3 and len(prev_scores) >= 3:
        cur_avg = sum(cur_scores) / len(cur_scores)
        prev_avg = sum(prev_scores) / len(prev_scores)
        if prev_avg > 0 and cur_avg < prev_avg * 0.70:
            return True, f"Media score v{cur_ver} ({cur_avg:.1f}) inferiore al 70% di v{cur_ver - 1} ({prev_avg:.1f})."
    return False, ""


def has_enough_signals(history: list[dict], current_prompts: dict) -> bool:
    """Guardrail anti-rumore: evita riscritture basate su pochissimi dati."""
    if FORCE_OPTIMIZE:
        return True
    cur_ver = int(current_prompts.get("version", 1))
    recent_tracks = [h for h in history if h.get("prompt_version") == cur_ver]
    rated_or_decided = [
        h for h in history
        if h.get("status") in ("approved", "rejected") or h.get("quality_rating") in ("top", "low")
    ]
    return len(recent_tracks) >= 3 or len(rated_or_decided) >= 5


def optimize_prompts(history: list[dict], current_prompts: dict) -> tuple[dict, str]:
    should_rb, rb_reason = check_rollback(history, current_prompts)
    if should_rb:
        restored = json.loads(json.dumps(current_prompts["previous_snapshot"]))
        restored["version"] = int(current_prompts.get("version", 1)) + 1
        restored["last_updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        restored["previous_snapshot"] = None
        return restored, f"ROLLBACK AUTOMATICO eseguito: {rb_reason}"

    if not has_enough_signals(history, current_prompts):
        return current_prompts, "Soglia minima anti-rumore non raggiunta (servono almeno 3 nuovi brani o 5 feedback)."

    scored = [h for h in history if h.get("yt_stats", {}).get("views", 0) > 0]
    scored.sort(key=lambda x: x["yt_stats"]["score"], reverse=True)

    top_tracks = scored[:5]
    bottom_tracks = scored[-5:] if len(scored) > 5 else []
    quality_top = [h for h in history if h.get("quality_rating") == "top"][-10:]
    quality_low = [h for h in history if h.get("quality_rating") == "low"][-10:]
    approved = [h for h in history if h.get("status") == "approved"][-10:]
    rejected = [h for h in history if h.get("status") == "rejected"][-10:]

    def _compact(items):
        out = []
        for t in items:
            rec = {
                "title": t.get("title"),
                "ch": t.get("channel"),
                "genre": t.get("genre"),
                "market": t.get("market"),
                "bpm": t.get("bpm"),
                "hook": t.get("thumbnail_hook"),
                "rating": t.get("quality_rating"),
                "stats": t.get("yt_stats"),
            }
            out.append({k: v for k, v in rec.items() if v not in (None, "", {})})
        return out

    prompt = f"""
Sei un Meta-Prompt Engineer specializzato in musica virale AI (YouTube Shorts, TikTok, Spotify).
Analizza i risultati normalizzati (views/giorno + engagement) e i voti qualita Audio/Cover per aggiornare prompts.json.

REGOLE RIGIDE:
- Ogni linea guida deve essere breve, concreta e azionabile (max 150 caratteri).
- Non inserire mai istruzioni che contraddicano lo schema JSON o il divieto di testo nelle copertine.
- Mantieni sempre la regola 80/20 nelle idee (2 idee sui pattern vincenti + 1 esplorativa).
- Ottimizza separatamente ItPhonk, spim ai project e Traduzioni Multilingua (sfruttando il campo market/lingua).

PROMPTS ATTUALI:
{json.dumps({k: v for k, v in current_prompts.items() if k != "previous_snapshot"}, ensure_ascii=False, separators=(",", ":"))}

TOP 5 YOUTUBE (score normalizzato views/giorno + engagement):
{json.dumps(_compact(top_tracks), ensure_ascii=False, separators=(",", ":"))}

BOTTOM 5 YOUTUBE:
{json.dumps(_compact(bottom_tracks), ensure_ascii=False, separators=(",", ":"))}

VOTATI AUDIO/COVER TOP SU TELEGRAM:
{json.dumps(_compact(quality_top), ensure_ascii=False, separators=(",", ":"))}

VOTATI QUALITA BASSA SU TELEGRAM:
{json.dumps(_compact(quality_low), ensure_ascii=False, separators=(",", ":"))}

ULTIME IDEE APPROVATE / SCARTATE:
Approvate: {json.dumps(_compact(approved), ensure_ascii=False, separators=(",", ":"))}
Scartate: {json.dumps(_compact(rejected), ensure_ascii=False, separators=(",", ":"))}
"""

    def _run_opt():
        r = client.models.generate_content(
            model=TEXT_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=OptimizedPrompts,
            ),
        )
        _USAGE.record_response(TEXT_MODEL, r, extra_kind="text")
        if r.parsed is None:
            raise ValueError("Risposta Gemini vuota o bloccata dai filtri.")
        return r.parsed

    res: OptimizedPrompts = _call_with_retry(_run_opt)

    snapshot = {k: v for k, v in current_prompts.items() if k != "previous_snapshot"}
    new_prompts = json.loads(json.dumps(snapshot))
    new_prompts["version"] = int(current_prompts.get("version", 1)) + 1
    new_prompts["last_updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    new_prompts["previous_snapshot"] = snapshot
    new_prompts["songwriting"]["itphonk"]["learned_guidelines"] = sanitize_rules(res.itphonk_songwriting, 7)
    new_prompts["songwriting"]["spim"]["learned_guidelines"] = sanitize_rules(res.spim_songwriting, 7)
    new_prompts["songwriting"]["traduzioni"]["learned_guidelines"] = sanitize_rules(res.traduzioni_songwriting, 7)
    new_prompts["cover_art"]["learned_guidelines"] = sanitize_rules(res.cover_art_guidelines, 5)
    new_prompts["ideas"]["learned_guidelines"] = sanitize_rules(res.ideas_guidelines, 5)

    return new_prompts, res.changelog_summary.strip()


def notify_telegram(version: int, updated_yt: int, summary: str):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    text = (
        f"🧠 <b>Prompt Auto-Optimizer v{version}</b>\n\n"
        f"📊 Video YouTube aggiornati: <b>{updated_yt}</b>\n"
        f"📝 <b>Esito:</b>\n{html.escape(summary)}"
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

    try:
        updated_yt = refresh_youtube_stats(history)
    except Exception as e:
        print(f"⚠️ Impossibile aggiornare stats YouTube (proseguo con feedback Telegram): {e}")
        updated_yt = 0
    compacted = compact_history(history)
    if compacted:
        print(f"🧹 Compattati {compacted} record rejected obsoleti in history.json.")
    save_json(HISTORY_FILE, history)

    new_prompts, summary = optimize_prompts(history, current_prompts)
    if new_prompts.get("version") != current_prompts.get("version"):
        save_json(PROMPTS_FILE, new_prompts)
        notify_telegram(new_prompts["version"], updated_yt, summary)
        print(f"✅ prompts.json aggiornato alla v{new_prompts['version']}: {summary}")
    else:
        print(f"ℹ️ Nessun aggiornamento applicato: {summary}")
    _USAGE.log_and_persist()


if __name__ == "__main__":
    main()
