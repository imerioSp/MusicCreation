"""Client per i dati analitici YouTube."""

import channels
import os
from datetime import datetime, timedelta, timezone

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

ANALYTICS_METRICS = (
    "views,estimatedMinutesWatched,averageViewDuration,"
    "averageViewPercentage,subscribersGained,subscribersLost,shares"
)


def get_youtube_analytics_service(channel_key: str):
    """Restituisce il client YouTube Analytics API v2 ereditando gli scope del refresh token (scopes=None)."""
    ch = str(channel_key or "").strip().lower()
    token_env = channels.env_name("YT_REFRESH_TOKEN", "channel_b") if channels.is_b(ch) else channels.env_name("YT_REFRESH_TOKEN", "channel_a")
    client_id = os.environ.get("YT_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YT_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get(token_env, "").strip()
    if not all([client_id, client_secret, refresh_token]):
        return None

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=None,
    )
    return build("youtubeAnalytics", "v2", credentials=creds, cache_discovery=False)


def _is_permission_or_api_error(err: Exception) -> bool:
    low = str(err).lower()
    return any(
        k in low
        for k in (
            "403",
            "401",
            "insufficient",
            "forbidden",
            "accessnotconfigured",
            "has not been used",
            "invalid_scope",
            "unauthorized",
        )
    )


def fetch_video_analytics_by_channel(
    channel_key: str,
    video_ids: list[str],
    *,
    lookback_days: int = 365,
    service=None,
    now_utc: datetime | None = None,
) -> tuple[dict[str, dict], bool]:
    """
    Scarica le metriche YouTube Analytics v2 per una lista di video dello stesso canale.
    Ritorna (metrics_by_video_id, permission_missing).
    """
    clean_ids = list(dict.fromkeys(str(v).strip() for v in (video_ids or []) if str(v).strip()))
    if not clean_ids:
        return {}, False

    svc = service or get_youtube_analytics_service(channel_key)
    if svc is None:
        return {}, False

    now = now_utc or datetime.now(timezone.utc)
    end_date = now.strftime("%Y-%m-%d")
    start_date = (now - timedelta(days=max(7, int(lookback_days)))).strftime("%Y-%m-%d")

    out: dict[str, dict] = {}
    perm_missing = False

    # Batch da 120 video per restare ampiamente sotto il limite lunghezza URL di Google APIs
    for i in range(0, len(clean_ids), 120):
        batch = clean_ids[i : i + 120]
        try:
            resp = (
                svc.reports()
                .query(
                    ids="channel==MINE",
                    startDate=start_date,
                    endDate=end_date,
                    metrics=ANALYTICS_METRICS,
                    dimensions="video",
                    filters=f"video=={','.join(batch)}",
                    maxResults=200,
                )
                .execute()
            )
        except Exception as err:
            if _is_permission_or_api_error(err):
                perm_missing = True
                print(
                    f"[YT Analytics] Permesso/API non attivo per {channel_key} "
                    f"(serve scope yt-analytics.readonly + YouTube Analytics API abilitata): {str(err)[:160]}"
                )
                break
            print(f"[YT Analytics] Errore query batch {channel_key}: {str(err)[:160]}")
            continue

        headers = [str(col.get("name") or "") for col in (resp.get("columnHeaders") or [])]
        for row in resp.get("rows") or []:
            if not isinstance(row, (list, tuple)) or len(row) != len(headers):
                continue
            rmap = dict(zip(headers, row))
            vid = str(rmap.get("video") or "").strip()
            if not vid:
                continue
            views = int(round(float(rmap.get("views") or 0)))
            subs_gained = int(round(float(rmap.get("subscribersGained") or 0)))
            subs_lost = int(round(float(rmap.get("subscribersLost") or 0)))
            net_subs = subs_gained - subs_lost
            shares = int(round(float(rmap.get("shares") or 0)))
            avg_pct = round(float(rmap.get("averageViewPercentage") or 0.0), 1)
            avg_dur = round(float(rmap.get("averageViewDuration") or 0.0), 1)
            watch_min = round(float(rmap.get("estimatedMinutesWatched") or 0.0), 1)
            subs_per_1k = round((net_subs / views) * 1000.0, 2) if views > 0 else 0.0

            out[vid] = {
                "analytics_views": views,
                "watch_minutes": watch_min,
                "avg_view_duration_s": avg_dur,
                "avg_view_pct": avg_pct,
                "subscribers_gained": subs_gained,
                "subscribers_lost": subs_lost,
                "net_subscribers": net_subs,
                "subs_per_1k_views": subs_per_1k,
                "shares": shares,
            }

    return out, perm_missing


def fetch_all_channels_analytics(
    video_ids_by_channel: dict[str, list[str]],
    *,
    lookback_days: int = 365,
) -> tuple[dict[str, dict], bool]:
    merged: dict[str, dict] = {}
    any_perm_missing = False
    for ch_key, vids in (video_ids_by_channel or {}).items():
        if not vids:
            continue
        data, perm_err = fetch_video_analytics_by_channel(ch_key, vids, lookback_days=lookback_days)
        merged.update(data)
        if perm_err:
            any_perm_missing = True
    return merged, any_perm_missing


def diagnose_video_bottleneck(stats: dict, is_short: bool = False) -> str:
    """
    Distingue se un video e frenato da retention musicale (intro/drop) oppure da packaging/CTR (titolo/cover),
    oppure se e un magnete di iscritti.
    """
    if not isinstance(stats, dict):
        return "no_data"
    avg_pct = stats.get("avg_view_pct")
    if avg_pct is None or float(avg_pct) <= 0.0:
        return "no_analytics"

    avg_pct = float(avg_pct)
    views = int(stats.get("views") or stats.get("analytics_views") or 0)
    days_online = max(1.0, float(stats.get("days_online") or 1.0))
    vpd = float(stats.get("views_per_day") or (views / days_online))
    net_subs = int(stats.get("net_subscribers") or 0)
    subs_per_1k = float(stats.get("subs_per_1k_views") or ((net_subs / views) * 1000.0 if views > 0 else 0.0))

    if views < 20:
        return "low_sample"

    low_ret_thresh = 65.0 if is_short else 35.0
    high_ret_thresh = 80.0 if is_short else 50.0
    low_vpd_thresh = 25.0 if is_short else 8.0

    if avg_pct < low_ret_thresh:
        return "weak_intro_retention"
    if net_subs >= 3 and subs_per_1k >= 8.0 and avg_pct >= (70.0 if is_short else 42.0):
        return "subscriber_magnet"
    if avg_pct >= high_ret_thresh and vpd < low_vpd_thresh:
        return "weak_packaging_ctr"
    return "balanced"


def enrich_catalog_with_analytics(catalog: list[dict], lookback_days: int = 365) -> tuple[int, bool]:
    """Arricchisce in-place i video pubblici del catalogo con avg_view_pct, net_subscribers e bottleneck_diagnosis."""
    by_ch: dict[str, list[str]] = {}
    for v in catalog or []:
        if str(v.get("privacy_status") or "").lower() != "public":
            continue
        vid = str(v.get("video_id") or "").strip()
        ch = str(v.get("channel") or "").strip().lower()
        if vid and ch:
            by_ch.setdefault(ch, []).append(vid)

    if not by_ch:
        return 0, False

    analytics_map, perm_missing = fetch_all_channels_analytics(by_ch, lookback_days=lookback_days)
    enriched = 0
    for v in catalog or []:
        vid = str(v.get("video_id") or "").strip()
        m = analytics_map.get(vid)
        if not m:
            continue
        v["avg_view_pct"] = m["avg_view_pct"]
        v["avg_view_duration_s"] = m["avg_view_duration_s"]
        v["watch_minutes"] = m["watch_minutes"]
        v["subscribers_gained"] = m["subscribers_gained"]
        v["net_subscribers"] = m["net_subscribers"]
        v["shares"] = m["shares"]
        diag = diagnose_video_bottleneck({**v, **m}, is_short=bool(v.get("is_short")))
        v["bottleneck_diagnosis"] = diag
        enriched += 1

    return enriched, perm_missing
