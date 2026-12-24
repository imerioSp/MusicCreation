"""Ottimizzazione dei prompt creativi e operativi."""

import channels
from pathlib import Path
import time
import html
import json
import os
from datetime import datetime, timezone
from usage_tracker import RunUsageTracker
from google import genai
from google.genai import types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from pydantic import BaseModel, Field
import ai_config
from ai.retry import call_with_retry
import ai_quality_tracker
from core_utils import load_json, save_json, send_telegram_resilient
from state_paths import state_path
import yt_analytics_client as ytac

GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY", "").strip()
FORCE_OPTIMIZE = os.environ.get("FORCE_OPTIMIZE", "0").strip() == "1"

HISTORY_FILE = state_path("history.json")
PROMPTS_FILE = state_path("prompts.json")
TEXT_MODEL = ai_config.TEXT_MODEL

client = ai_config.get_genai_client(api_key=GOOGLE_API_KEY) if GOOGLE_API_KEY else None
_USAGE = RunUsageTracker("optimize_prompts.py")


class OptimizedPrompts(BaseModel):
    channel_b_songwriting: list[str] = Field(min_length=2, max_length=7)
    channel_a_songwriting: list[str] = Field(min_length=2, max_length=7)
    traduzioni_songwriting: list[str] = Field(min_length=2, max_length=7)
    cover_art_guidelines: list[str] = Field(min_length=2, max_length=5)
    ideas_guidelines: list[str] = Field(min_length=2, max_length=5)
    changelog_summary: str



def _call_with_retry(fn, retries=3, delays=(5, 15, 30)):
    return call_with_retry(
        fn,
        retries=retries,
        delays=delays,
        error_message="Chiamata API fallita dopo {retries} tentativi: {error}",
    )


def _infer_provider_from_model(model_id: str) -> str:
    low = str(model_id or "").strip().lower()
    if low.startswith("openrouter/"):
        return "openrouter_free"
    if low.startswith("opencode/"):
        return "opencode_free"
    if low.startswith("opencode-go/"):
        return "opencode_go"
    return "gemini"


def sync_domain_feedback_to_quality_tracker(
    history: list[dict],
    *,
    history_file: str | Path | None = None,
) -> int:
    """Invia a ai_quality_tracker i voti reali Telegram (top/low) non ancora sincronizzati (idempotente)."""
    synced = 0
    for item in history or []:
        if not isinstance(item, dict) or item.get("ai_feedback_synced"):
            continue
        rating = str(item.get("quality_rating") or "").strip().lower()
        if rating not in ("top", "low"):
            continue
        model_id = str(item.get("text_model_used") or TEXT_MODEL).strip() or TEXT_MODEL
        provider = _infer_provider_from_model(model_id)
        ai_quality_tracker.record_domain_feedback(
            task_kind="song_lyrics",
            provider=provider,
            model_id=model_id,
            positive=(rating == "top"),
            reason=f"telegram_rate_{rating}",
            history_file=history_file,
        )
        item["ai_feedback_synced"] = True
        synced += 1
    return synced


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


def compute_normalized_score(stats: dict, days_online: float = 1.0) -> float:
    """
    Calcola uno score normalizzato basato su views/giorno, engagement e (se disponibili da YouTube Analytics)
    retention media (averageViewPercentage) + conversione iscritti netti.
    """
    views = int(stats.get("views", 0) or 0)
    likes = int(stats.get("likes", 0) or 0)
    comments = int(stats.get("comments", 0) or 0)
    shares = int(stats.get("shares", 0) or 0)
    safe_days = max(1.0, float(days_online))
    views_per_day = views / safe_days
    engagement_rate = ((likes + comments * 5 + shares * 3) / views) if views > 0 else 0.0
    base_score = views_per_day * (1.0 + min(engagement_rate * 10.0, 3.0))

    avg_pct = stats.get("avg_view_pct")
    if avg_pct is not None and float(avg_pct) > 0.0:
        # 45% di retention = 1.0x; <25% penalizza fino a 0.65x; >=75% premia fino a 1.55x
        ret_mult = max(0.65, min(1.55, 0.55 + (float(avg_pct) / 100.0)))
        base_score *= ret_mult

    net_subs = stats.get("net_subscribers")
    if net_subs is not None and int(net_subs) != 0:
        sub_bonus = max(-5.0, min(40.0, (int(net_subs) / safe_days) * 12.0))
        base_score = max(0.0, base_score + sub_bonus)

    return round(base_score, 2)


def _build_youtube_read_client():
    """Usa OAuth YouTube se configurato (evita 403 su AI Studio key), altrimenti fallback su GOOGLE_API_KEY."""
    cid = os.environ.get("YT_CLIENT_ID", "").strip()
    csec = os.environ.get("YT_CLIENT_SECRET", "").strip()
    rt = (
        os.environ.get(channels.env_name("YT_REFRESH_TOKEN", "channel_a"), "").strip()
        or os.environ.get(channels.env_name("YT_REFRESH_TOKEN", "channel_b"), "").strip()
    )
    if cid and csec and rt:
        creds = Credentials(
            token=None,
            refresh_token=rt,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=cid,
            client_secret=csec,
            scopes=None,
        )
        return build("youtube", "v3", credentials=creds, cache_discovery=False)
    return build("youtube", "v3", developerKey=GOOGLE_API_KEY, cache_discovery=False)


def refresh_youtube_stats(history: list[dict]) -> int:
    """Aggiorna views/likes/comments da Data API v3 e retention/iscritti da YouTube Analytics API v2."""
    video_ids = []
    vids_by_channel = {"channel_b": [], "channel_a": []}
    for item in history:
        ch_low = str(item.get("channel", "")).lower()
        ch_key = "channel_b" if channels.is_b(ch_low) else "channel_a"
        for vid in item.get("youtube_video_ids", []):
            if vid:
                if vid not in video_ids:
                    video_ids.append(vid)
                if vid not in vids_by_channel[ch_key]:
                    vids_by_channel[ch_key].append(vid)

    if not video_ids:
        return 0

    youtube = build("youtube", "v3", developerKey=GOOGLE_API_KEY)
    now = datetime.now(timezone.utc)
    stats_by_id = {}

    for i in range(0, len(video_ids), 50):
        batch = video_ids[i : i + 50]
        resp = youtube.videos().list(part="statistics,snippet,contentDetails", id=",".join(batch)).execute()
        for v in resp.get("items", []):
            s = v.get("statistics", {})
            snip = v.get("snippet", {})
            pub_str = snip.get("publishedAt", "")
            days_online = 1.0
            if pub_str:
                try:
                    pub_dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
                    days_online = max(1.0, (now - pub_dt).total_seconds() / 86400.0)
                except ValueError:
                    days_online = 1.0
            title_low = str(snip.get("title") or "").lower()
            raw = {
                "views": int(s.get("viewCount", 0)),
                "likes": int(s.get("likeCount", 0)),
                "comments": int(s.get("commentCount", 0)),
                "days_online": round(days_online, 1),
                "is_short": "#shorts" in title_low,
            }
            raw["score"] = compute_normalized_score(raw, days_online)
            stats_by_id[v["id"]] = raw

    # Integrazione YouTube Analytics API v2 (graceful fallback se scope non ancora attivo)
    analytics_by_id, perm_missing = ytac.fetch_all_channels_analytics(vids_by_channel, lookback_days=365)
    if analytics_by_id:
        print(f"[YT Analytics] Arricchiti {len(analytics_by_id)} video con retention media e iscritti.")
    elif perm_missing:
        print("[YT Analytics] Scope yt-analytics.readonly non ancora presente sui token: uso solo Data API v3.")

    for vid, raw in stats_by_id.items():
        am = analytics_by_id.get(vid)
        if am:
            raw.update({
                "avg_view_pct": am["avg_view_pct"],
                "avg_view_duration_s": am["avg_view_duration_s"],
                "watch_minutes": am["watch_minutes"],
                "subscribers_gained": am["subscribers_gained"],
                "subscribers_lost": am["subscribers_lost"],
                "net_subscribers": am["net_subscribers"],
                "subs_per_1k_views": am["subs_per_1k_views"],
                "shares": am["shares"],
            })
            raw["score"] = compute_normalized_score(raw, raw["days_online"])

    updated = 0
    for item in history:
        vids = item.get("youtube_video_ids", [])
        if not vids:
            continue
        agg = {"views": 0, "likes": 0, "comments": 0, "score": 0.0}
        found = False
        weighted_ret_num = 0.0
        weighted_ret_den = 0.0
        watch_min_tot = 0.0
        subs_gained_tot = 0
        subs_lost_tot = 0
        shares_tot = 0
        has_analytics = False
        max_days = 1.0

        for vid in vids:
            st = stats_by_id.get(vid)
            if not st:
                continue
            found = True
            agg["views"] += st["views"]
            agg["likes"] += st["likes"]
            agg["comments"] += st["comments"]
            agg["score"] = round(agg["score"] + st["score"], 2)
            max_days = max(max_days, float(st.get("days_online") or 1.0))

            if st.get("avg_view_pct") is not None:
                has_analytics = True
                w = max(1.0, float(st.get("views") or 1.0))
                weighted_ret_num += float(st["avg_view_pct"]) * w
                weighted_ret_den += w
                watch_min_tot += float(st.get("watch_minutes") or 0.0)
                subs_gained_tot += int(st.get("subscribers_gained") or 0)
                subs_lost_tot += int(st.get("subscribers_lost") or 0)
                shares_tot += int(st.get("shares") or 0)

        if found:
            if has_analytics and weighted_ret_den > 0:
                agg["avg_view_pct"] = round(weighted_ret_num / weighted_ret_den, 1)
                agg["watch_minutes"] = round(watch_min_tot, 1)
                agg["subscribers_gained"] = subs_gained_tot
                agg["subscribers_lost"] = subs_lost_tot
                agg["net_subscribers"] = subs_gained_tot - subs_lost_tot
                agg["shares"] = shares_tot
                agg["days_online"] = round(max_days, 1)
                agg["bottleneck_diagnosis"] = ytac.diagnose_video_bottleneck(agg, is_short=False)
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


def _as_number(value, cast=float):
    """Converte un valore in numero, restituendo None per dati legacy mancanti o corrotti."""
    try:
        return cast(value)
    except (TypeError, ValueError):
        return None


def check_rollback(history: list[dict], current_prompts: dict) -> tuple[bool, str]:
    """Verifica se la versione corrente sta performando peggio della precedente (<70%)."""
    cur_ver = _as_number(current_prompts.get("version"), int)
    if cur_ver is None:
        cur_ver = 1
    prev_snap = current_prompts.get("previous_snapshot")
    if cur_ver <= 1 or not isinstance(prev_snap, dict) or not prev_snap:
        return False, ""
    prev_ver = _as_number(prev_snap.get("version"), int)
    if prev_ver is None:
        prev_ver = cur_ver - 1

    def _scores_for_version(ver):
        scores = []
        for h in history:
            if not isinstance(h, dict):
                continue
            st = h.get("yt_stats")
            if not isinstance(st, dict) or _as_number(h.get("prompt_version"), int) != ver:
                continue
            views = _as_number(st.get("views"), int)
            score = _as_number(st.get("score"), float)
            if views is None or views <= 0 or score is None:
                continue
            scores.append(score)
        return scores

    cur_scores = _scores_for_version(cur_ver)
    prev_scores = _scores_for_version(prev_ver)

    if len(cur_scores) >= 3 and len(prev_scores) >= 3:
        cur_avg = sum(cur_scores) / len(cur_scores)
        prev_avg = sum(prev_scores) / len(prev_scores)
        if prev_avg > 0 and cur_avg < prev_avg * 0.70:
            return True, f"Media score v{cur_ver} ({cur_avg:.1f}) inferiore al 70% di v{prev_ver} ({prev_avg:.1f})."
    return False, ""


def _scored_history(history: list[dict]) -> list[dict]:
    """Record con views>0 e score numerico, ordinati per score decrescente (tollera dati legacy)."""
    scored = []
    for h in history:
        if not isinstance(h, dict):
            continue
        st = h.get("yt_stats")
        if not isinstance(st, dict):
            continue
        views = _as_number(st.get("views"), int)
        score = _as_number(st.get("score"), float)
        if views is None or views <= 0 or score is None:
            continue
        scored.append((score, h))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [h for _, h in scored]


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

    scored = _scored_history(history)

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
- USA I DATI YOUTUBE ANALYTICS (avg_view_pct, net_subscribers, bottleneck_diagnosis) se presenti in stats:
  * weak_intro_retention (retention bassa): rafforza le regole songwriting su hook 0-3s, drop piu rapido ed energia vocale.
  * weak_packaging_ctr (alta retention ma poche views/gg): NON cambiare la formula musicale; migliora le regole cover_art/hook CTR.
  * subscriber_magnet (alto tasso nuovi iscritti): replica il format/tema nelle linee guida ideas e songwriting.
- Ottimizza separatamente {channels.B()}, {channels.A()} e Traduzioni Multilingua (sfruttando il campo market/lingua).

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
        r = ai_config.smart_generate_content(client, 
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
    new_prompts["songwriting"]["channel_b"]["learned_guidelines"] = sanitize_rules(res.channel_b_songwriting, 7)
    new_prompts["songwriting"]["channel_a"]["learned_guidelines"] = sanitize_rules(res.channel_a_songwriting, 7)
    new_prompts["songwriting"]["traduzioni"]["learned_guidelines"] = sanitize_rules(res.traduzioni_songwriting, 7)
    new_prompts["cover_art"]["learned_guidelines"] = sanitize_rules(res.cover_art_guidelines, 5)
    new_prompts["ideas"]["learned_guidelines"] = sanitize_rules(res.ideas_guidelines, 5)

    return new_prompts, res.changelog_summary.strip()


def notify_telegram(version: int, updated_yt: int, summary: str):
    text = (
        f"🧠 <b>Prompt Auto-Optimizer v{version}</b>\n\n"
        f"📊 Video YouTube aggiornati: <b>{updated_yt}</b>\n"
        f"📝 <b>Esito:</b>\n{html.escape(summary)}"
    )
    send_telegram_resilient(text, log_prefix="OptimizePrompts")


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
    synced_fb = sync_domain_feedback_to_quality_tracker(history)
    if synced_fb:
        print(f"🎯 Sincronizzati {synced_fb} voti reali Telegram in ai_quality_history.json.")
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
