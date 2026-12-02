import html
import inspect
import os
import statistics
import time
from datetime import datetime, timezone

from core_utils import atomic_write_json, load_json_safe
from state_paths import state_path
import yt_audit_common as yac
import yt_catalog_audit as yca

CHECKS_FILE = state_path("yt_launch_checks.json")
MAX_EXPRESS_PROPOSALS_PER_RUN = int(os.environ.get("MAX_EXPRESS_PROPOSALS_PER_RUN", "4"))

# Finestre di controllo (in ore dalla pubblicazione) e soglie vs mediana canale/formato
CHECK_STAGES = [
    {
        "stage": "48h",
        "label": "48H",
        "icon": "🚨",
        "min_hours": float(os.environ.get("EXPRESS_48H_MIN_H", "36")),
        "max_hours": float(os.environ.get("EXPRESS_48H_MAX_H", "72")),
        "under_ratio": float(os.environ.get("EXPRESS_48H_UNDER_RATIO", "0.55")),
        "breakout_ratio": 1.45,
        "min_breakout_views": 80,
        "focus": "CTR & Hook iniziale (Titolo + Cover)",
        "diagnostic_flag": "express_48h_underperforming",
        "force_thumb_check": False,
    },
    {
        "stage": "7d",
        "label": "7G",
        "icon": "📅",
        "min_hours": float(os.environ.get("EXPRESS_7D_MIN_H", "144")),   # 6 giorni
        "max_hours": float(os.environ.get("EXPRESS_7D_MAX_H", "216")),   # 9 giorni
        "under_ratio": float(os.environ.get("EXPRESS_7D_UNDER_RATIO", "0.65")),
        "breakout_ratio": 1.35,
        "min_breakout_views": 200,
        "focus": "SEO & Discovery Settimana 1",
        "diagnostic_flag": "express_7d_underperforming",
        "force_thumb_check": True,
    },
    {
        "stage": "30d",
        "label": "30G",
        "icon": "🗓️",
        "min_hours": float(os.environ.get("EXPRESS_30D_MIN_H", "672")),  # 28 giorni
        "max_hours": float(os.environ.get("EXPRESS_30D_MAX_H", "840")),  # 35 giorni
        "under_ratio": float(os.environ.get("EXPRESS_30D_UNDER_RATIO", "0.70")),
        "breakout_ratio": 1.30,
        "min_breakout_views": 500,
        "focus": "Rilancio Long-Tail & Catalogo Evergreen",
        "diagnostic_flag": "express_30d_underperforming",
        "force_thumb_check": True,
    },
]


def hours_since(iso_str: str, now_utc: datetime | None = None) -> float | None:
    """Restituisce le ore esatte trascorse da published_at (None se non parsabile)."""
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        now = now_utc or datetime.now(timezone.utc)
        return max(0.0, (now - dt).total_seconds() / 3600.0)
    except Exception:
        return None


def detect_stage_for_age(age_hours: float | None) -> dict | None:
    if age_hours is None:
        return None
    for cfg in CHECK_STAGES:
        if cfg["min_hours"] <= age_hours <= cfg["max_hours"]:
            return cfg
    return None


def compute_channel_benchmarks(catalog: list[dict], now_utc: datetime | None = None) -> dict:
    """Calcola mediana views/gg, views ed engagement per (channel, is_short) su video pubblici."""
    groups: dict[tuple[str, bool], list[dict]] = {}
    for v in catalog or []:
        if str(v.get("privacy_status") or "").lower() != "public":
            continue
        key = (str(v.get("channel") or ""), bool(v.get("is_short")))
        groups.setdefault(key, []).append(v)

    benchmarks: dict[tuple[str, bool], dict] = {}
    for key, vids in groups.items():
        _, is_short = key
        # Esclude i video troppo nuovi (<36h) dal baseline se ci sono almeno 3 video maturi
        mature = []
        for v in vids:
            ah = hours_since(v.get("published_at", ""), now_utc=now_utc)
            if ah is None or ah >= 36.0:
                mature.append(v)
        sample = mature if len(mature) >= 3 else vids

        vpds = [float(v.get("views_per_day") or 0.0) for v in sample]
        views_list = [int(v.get("views") or 0) for v in sample]
        engs = [float(v.get("engagement_rate") or 0.0) for v in sample]

        min_floor = 5.0 if is_short else 2.0
        med_vpd = statistics.median(vpds) if vpds else min_floor
        if len(sample) < 3:
            med_vpd = max(med_vpd, min_floor)

        benchmarks[key] = {
            "median_vpd": round(max(0.5, float(med_vpd)), 2),
            "median_views": int(round(statistics.median(views_list))) if views_list else 0,
            "median_engagement": round(float(statistics.median(engs)) if engs else 0.0, 4),
            "sample_size": len(sample),
        }
    return benchmarks


def evaluate_video_checkpoint(
    video: dict,
    stage_cfg: dict,
    benchmark: dict,
    age_hours: float,
) -> dict:
    """Valuta un video rispetto alla mediana del canale per lo stage (48h / 7d / 30d)."""
    views = int(video.get("views") or 0)
    age_days_exact = max(0.5, age_hours / 24.0)
    vpd = round(views / age_days_exact, 2)
    med_vpd = max(0.5, float(benchmark.get("median_vpd") or 2.0))
    med_eng = float(benchmark.get("median_engagement") or 0.0)
    eng = float(video.get("engagement_rate") or 0.0)
    ratio = vpd / med_vpd
    ratio_pct = int(round(ratio * 100))

    seo_fn = getattr(yca, "seo_health_score", None)
    seo_score = int(seo_fn(video)) if callable(seo_fn) else 80

    stage = stage_cfg["stage"]
    reasons: list[str] = []
    verdict = "on_track"

    if ratio >= stage_cfg["breakout_ratio"] and views >= stage_cfg["min_breakout_views"]:
        verdict = "breakout"
        reasons.append(f"Sopra mediana ({vpd}/gg vs {med_vpd}/gg, {ratio_pct}%)")
    else:
        if ratio < stage_cfg["under_ratio"]:
            verdict = "underperforming"
            reasons.append(f"Views/gg sotto mediana ({vpd} vs {med_vpd}/gg, {ratio_pct}%)")
        if stage == "7d" and seo_score < 75:
            verdict = "underperforming"
            reasons.append(f"SEO migliorabile ({seo_score}/100)")
        if stage == "30d" and med_eng > 0 and eng >= med_eng * 1.25 and ratio < 1.0:
            verdict = "underperforming"
            reasons.append(f"Sleeping gem (engagement {eng:.3f} > med {med_eng:.3f} con views sotto media)")

    return {
        "stage": stage,
        "label": stage_cfg["label"],
        "icon": stage_cfg["icon"],
        "focus": stage_cfg["focus"],
        "age_hours": round(age_hours, 1),
        "views": views,
        "video_vpd": vpd,
        "median_vpd": med_vpd,
        "ratio_pct": ratio_pct,
        "seo_score": seo_score,
        "verdict": verdict,
        "reasons": reasons,
    }


def _call_generate_proposal(video: dict, prompts_cfg: dict, drive_ctx: dict | None = None):
    fn = yca.generate_proposal_for_video
    params = inspect.signature(fn).parameters
    kwargs = {}
    if "drive_context" in params and drive_ctx:
        kwargs["drive_context"] = drive_ctx
    return fn(video, prompts_cfg, **kwargs)


def _call_generate_thumbnail(prop, proposal_id: str, channel_key: str):
    fn = yca.generate_preview_thumbnail
    params = inspect.signature(fn).parameters
    kwargs = {}
    if "hook_text" in params:
        kwargs["hook_text"] = getattr(prop, "thumbnail_hook", "") or ""
    if "title_text" in params:
        kwargs["title_text"] = getattr(prop, "thumbnail_title_text", "") or ""
    if "badge_text" in params:
        kwargs["badge_text"] = "ITPHONK" if channel_key == "itphonk" else "SPIM AI"
    if "channel" in params:
        kwargs["channel"] = channel_key
    return fn(prop.thumbnail_prompt, proposal_id, **kwargs)


def send_breakout_alert(video: dict, ev: dict) -> None:
    ch_badge = "🔥 ItPhonk" if video.get("channel") == "itphonk" else "🎵 spim ai project"
    kind = "Short" if video.get("is_short") else "16:9"
    vid_url = f"https://youtu.be/{video['video_id']}"
    msg = (
        f"🚀 <b>BREAKOUT HIT ({ev['label']}) — {ch_badge} | {kind}</b>\n"
        f"🔗 {vid_url}\n"
        f"🎬 <b>{html.escape(str(video.get('title') or '')[:90])}</b>\n"
        f"📈 <b>{ev['views']} views</b> ({ev['video_vpd']}/gg vs mediana {ev['median_vpd']}/gg • <b>{ev['ratio_pct']}%</b>)\n"
        f"<i>✅ Ottima partenza: nessuna modifica consigliata per non interrompere la spinta algoritmica.</i>"
    )
    yca.tg_post(
        "sendMessage",
        payload={
            "chat_id": yca.TELEGRAM_CHAT_ID,
            "text": msg,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
    )


def run_express_checks(
    catalog: list[dict],
    proposals: list[dict],
    checks_state: dict,
    prompts_cfg: dict,
    *,
    now_utc: datetime | None = None,
    max_proposals: int = MAX_EXPRESS_PROPOSALS_PER_RUN,
) -> dict:
    """Esegue la valutazione 48h/7d/30d, genera le proposte urgenti e aggiorna stato/proposte."""
    now = now_utc or datetime.now(timezone.utc)
    benchmarks = compute_channel_benchmarks(catalog, now_utc=now)
    pending_ids = {
        str(p.get("video_id") or "")
        for p in (proposals or [])
        if isinstance(p, dict) and p.get("status") == "pending"
    }

    candidates = []
    for v in catalog or []:
        if str(v.get("privacy_status") or "").lower() != "public":
            continue
        vid = str(v.get("video_id") or "").strip()
        if not vid:
            continue
        age_h = hours_since(v.get("published_at", ""), now_utc=now)
        stage_cfg = detect_stage_for_age(age_h)
        if not stage_cfg:
            continue

        vid_record = checks_state.get(vid) if isinstance(checks_state.get(vid), dict) else {}
        done_stages = vid_record.get("stages") if isinstance(vid_record.get("stages"), dict) else {}
        if stage_cfg["stage"] in done_stages:
            continue

        b_key = (str(v.get("channel") or ""), bool(v.get("is_short")))
        bench = benchmarks.get(b_key, {"median_vpd": 3.0, "median_views": 0, "median_engagement": 0.0, "sample_size": 0})
        ev = evaluate_video_checkpoint(v, stage_cfg, bench, age_h)
        # Priorita: prima 48h (finestra piu urgente), poi ratio piu basso
        stage_prio = {"48h": 0, "7d": 1, "30d": 2}.get(stage_cfg["stage"], 3)
        candidates.append((stage_prio, ev["ratio_pct"], v, stage_cfg, ev))

    candidates.sort(key=lambda item: (item[0], item[1]))

    stats = {
        "checked": 0,
        "proposed": 0,
        "breakouts": 0,
        "on_track": 0,
        "skipped_pending": 0,
        "created_ids": [],
    }
    ts = int(now.timestamp())
    batch_id = f"exp{ts}"

    for _, _, v, stage_cfg, ev in candidates:
        vid = v["video_id"]
        stage = stage_cfg["stage"]
        stats["checked"] += 1

        rec_state = checks_state.setdefault(
            vid,
            {"channel": v.get("channel", ""), "title": str(v.get("title") or "")[:100], "stages": {}},
        )
        rec_state["title"] = str(v.get("title") or "")[:100]

        if ev["verdict"] == "breakout":
            try:
                send_breakout_alert(v, ev)
            except Exception as e:
                print(f"[!] Errore invio alert breakout {vid}: {e}")
            rec_state["stages"][stage] = {
                "checked_at": now.isoformat(),
                "verdict": "breakout",
                "views": ev["views"],
                "vpd": ev["video_vpd"],
                "median_vpd": ev["median_vpd"],
                "ratio_pct": ev["ratio_pct"],
            }
            stats["breakouts"] += 1
            continue

        if ev["verdict"] == "on_track":
            rec_state["stages"][stage] = {
                "checked_at": now.isoformat(),
                "verdict": "on_track",
                "views": ev["views"],
                "vpd": ev["video_vpd"],
                "median_vpd": ev["median_vpd"],
                "ratio_pct": ev["ratio_pct"],
            }
            stats["on_track"] += 1
            continue

        # Underperforming
        if vid in pending_ids:
            stats["skipped_pending"] += 1
            print(f"[Express {stage}] Salto {vid}: proposta gia pending in yt_audit_proposals.json.")
            continue

        if stats["proposed"] >= max_proposals:
            print(f"[Express {stage}] Limite {max_proposals} proposte/run raggiunto, rimando {vid} al prossimo giro.")
            continue

        try:
            v_enriched = dict(v)
            flags = list(v_enriched.get("diagnostic_flags") or [])
            if stage_cfg["diagnostic_flag"] not in flags:
                flags.append(stage_cfg["diagnostic_flag"])
            v_enriched["diagnostic_flags"] = flags
            v_enriched["express_stage"] = stage

            # A 7d/30d verifica se la cover esistente e gia buona per risparmiare crediti immagine
            skip_thumb_check = False
            if not v_enriched.get("is_short") and stage_cfg.get("force_thumb_check"):
                chk_fn = getattr(yca, "is_existing_thumbnail_already_optimized", None)
                if callable(chk_fn):
                    try:
                        already_ok, _ = chk_fn(v_enriched)
                        skip_thumb_check = bool(already_ok)
                    except Exception:
                        skip_thumb_check = False

            prop = _call_generate_proposal(v_enriched, prompts_cfg)
            if skip_thumb_check or v_enriched.get("is_short"):
                prop.suggest_new_thumbnail = False
                prop.thumbnail_prompt = ""

            pid = f"exp{stage}_{ts}_{vid}"
            thumb_path = None
            if prop.suggest_new_thumbnail and prop.thumbnail_prompt:
                thumb_path = _call_generate_thumbnail(prop, pid, v_enriched["channel"])

            record = {
                "id": pid,
                "batch_id": batch_id,
                "source": "express_check",
                "channel": v_enriched["channel"],
                "video_id": vid,
                "status": "pending",
                "prompt_version": prompts_cfg.get("version", 1),
                "created_at": now.isoformat(),
                "preview_thumb_path": thumb_path,
                "express_check": {
                    "stage": stage,
                    "label": stage_cfg["label"],
                    "icon": stage_cfg["icon"],
                    "focus": stage_cfg["focus"],
                    "age_hours": ev["age_hours"],
                    "views": ev["views"],
                    "video_vpd": ev["video_vpd"],
                    "median_vpd": ev["median_vpd"],
                    "ratio_pct": ev["ratio_pct"],
                    "reasons": ev["reasons"],
                },
                "current": v_enriched,
                "proposed": prop.model_dump(),
            }
            yca.send_proposal_card(record)
            proposals.append(record)
            pending_ids.add(vid)
            stats["proposed"] += 1
            stats["created_ids"].append(pid)

            rec_state["stages"][stage] = {
                "checked_at": now.isoformat(),
                "verdict": "underperforming",
                "views": ev["views"],
                "vpd": ev["video_vpd"],
                "median_vpd": ev["median_vpd"],
                "ratio_pct": ev["ratio_pct"],
                "proposal_id": pid,
            }
        except Exception as err:
            print(f"[!] Errore Check Express {stage} per {vid}: {err}")

    # Limita crescita storica del file stato (ultimi 400 video)
    if len(checks_state) > 400:
        keys = list(checks_state.keys())[-400:]
        for k in list(checks_state.keys()):
            if k not in keys:
                checks_state.pop(k, None)

    return stats


def main():
    proposals = load_json_safe(yac.PROPOSALS_FILE, [])
    if not isinstance(proposals, list):
        proposals = []
    checks_state = load_json_safe(CHECKS_FILE, {})
    if not isinstance(checks_state, dict):
        checks_state = {}
    prompts_cfg = load_json_safe(yac.PROMPTS_FILE, {"version": 1, "guidelines": {}})
    if not isinstance(prompts_cfg, dict):
        prompts_cfg = {"version": 1, "guidelines": {}}

    full_catalog = []
    for ch in ("itphonk", "spim"):
        try:
            yt = yac.get_youtube_service(ch)
            if not yt:
                continue
            vids = yca.fetch_full_catalog(yt, ch)
            print(f"[Express] Scansionati {len(vids)} video su {ch}.")
            full_catalog.extend(vids)
        except Exception as e:
            print(f"[!] Errore scansione catalogo {ch}: {e}")

    stats = run_express_checks(full_catalog, proposals, checks_state, prompts_cfg)

    atomic_write_json(CHECKS_FILE, checks_state)
    if stats["proposed"] > 0:
        atomic_write_json(yac.PROPOSALS_FILE, proposals)

    ut = getattr(yca, "_UT", None)
    if ut is not None:
        ut.script_name = "yt_launch_express_check.py"
        ut.log_and_persist()

    print(
        f"✅ [Express Check] valutati={stats['checked']} | proposte={stats['proposed']} | "
        f"breakout={stats['breakouts']} | on_track={stats['on_track']} | skip_pending={stats['skipped_pending']}"
    )


if __name__ == "__main__":
    main()
