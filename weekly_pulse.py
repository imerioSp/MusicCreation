import html
import json
import os
from datetime import datetime, timezone
import requests

import subscriptions_tracker
from state_paths import state_path

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

HISTORY_FILE = state_path("history.json")
PROMPTS_FILE = state_path("prompts.json")
GMAIL_PROMPTS_FILE = state_path("gmail_prompts.json")
YT_AUDIT_PROMPTS_FILE = state_path("yt_audit_prompts.json")
YT_AUDIT_HISTORY_FILE = state_path("yt_audit_history.json")
CURATORS_HISTORY_FILE = state_path("curators_history.json")
PENDING_EMAILS_FILE = state_path("pending_emails.json")
PENDING_UNSUBS_FILE = state_path("pending_unsubscribes.json")
SUBSCRIPTIONS_FILE = state_path("subscriptions.json")
YT_PLAYLIST_PROPOSALS_FILE = state_path("yt_playlist_proposals.json")
PENDING_REPLIES_FILE = state_path("pending_comment_replies.json")
SOCIAL_AUDIT_PROMPTS_FILE = state_path("social_audit_prompts.json")
SOCIAL_AUDIT_PROPOSALS_FILE = state_path("social_audit_proposals.json")
SCHEDULER_PROFILE_FILE = state_path("scheduler_profile.json")
AI_USAGE_LOG_FILE = state_path("ai_usage_log.json")


def _load_json(path: str, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _as_list(value) -> list:
    """Garantisce una lista: uno stato JSON corrotto (dict/None) non deve rompere il pulse."""
    return value if isinstance(value, list) else []


def _safe_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _sub_monthly_eur(sub: dict) -> float:
    """Wrapper retrocompatibile: usa l'unica implementazione in subscriptions_tracker."""
    return subscriptions_tracker.monthly_cost_eur(sub)


def build_weekly_pulse_html() -> str:
    history = _as_list(_load_json(HISTORY_FILE, []))
    p_music = _load_json(PROMPTS_FILE, {})
    p_gmail = _load_json(GMAIL_PROMPTS_FILE, {})
    p_yt = _load_json(YT_AUDIT_PROMPTS_FILE, {})
    yt_hist = _as_list(_load_json(YT_AUDIT_HISTORY_FILE, []))
    curators = _as_list(_load_json(CURATORS_HISTORY_FILE, []))
    p_mails = _as_list(_load_json(PENDING_EMAILS_FILE, []))
    p_unsubs = _as_list(_load_json(PENDING_UNSUBS_FILE, []))
    subs = _as_list(_load_json(SUBSCRIPTIONS_FILE, []))
    p_pl = _as_list(_load_json(YT_PLAYLIST_PROPOSALS_FILE, []))
    p_reps = _as_list(_load_json(PENDING_REPLIES_FILE, []))
    p_social = _load_json(SOCIAL_AUDIT_PROMPTS_FILE, {})
    p_soc_props = _as_list(_load_json(SOCIAL_AUDIT_PROPOSALS_FILE, []))
    sched_prof = _load_json(SCHEDULER_PROFILE_FILE, {})

    now_str = datetime.now(timezone.utc).strftime("%d/%m/%Y")
    lines = [f"📡 <b>Weekly Creator Pulse — {now_str}</b>\n"]

    # 1) Top brani YouTube
    scored_tracks = [
        h for h in history
        if isinstance(h, dict)
        and isinstance(h.get("yt_stats"), dict)
        and _safe_int(h["yt_stats"].get("views", 0)) > 0
    ]
    scored_tracks.sort(key=lambda x: _safe_float(x["yt_stats"].get("score", 0.0)), reverse=True)
    lines.append("<b>🏆 Top Brani (Score Normalizzato)</b>")
    if scored_tracks:
        for t in scored_tracks[:3]:
            st = t["yt_stats"]
            title = html.escape(str(t.get("title", "Senza titolo"))[:38])
            ch = html.escape(str(t.get("channel", "")))
            lines.append(
                f"• <b>{title}</b> (<i>{ch}</i>): {_safe_int(st.get('views', 0))} views • score <b>{st.get('score', 0)}</b>"
            )
    else:
        lines.append("• <i>Nessuna statistica YouTube ancora aggregata.</i>")

    # 2) Versioni prompt & auto-optimizer
    v_m = p_music.get("version", 1) if isinstance(p_music, dict) else 1
    v_g = p_gmail.get("version", 1) if isinstance(p_gmail, dict) else 1
    v_y = p_yt.get("version", 1) if isinstance(p_yt, dict) else 1
    v_s = p_social.get("version", 1) if isinstance(p_social, dict) else 1
    v_sch = sched_prof.get("version", 1) if isinstance(sched_prof, dict) else 1
    rb_m = "attivo" if (isinstance(p_music, dict) and p_music.get("previous_snapshot")) else "no"
    rb_y = "attivo" if (isinstance(p_yt, dict) and p_yt.get("previous_snapshot")) else "no"
    lines.append(
        f"\n<b>🧠 Auto-Optimizer Prompt</b>\n"
        f"• Musica: <b>v{v_m}</b> (rb: {rb_m}) | Gmail: <b>v{v_g}</b> | YT Audit: <b>v{v_y}</b> (rb: {rb_y}) | Social: <b>v{v_s}</b> | Scheduler: <b>v{v_sch}</b>"
    )

    # 3) CRM Curatori + Risposte commenti + Coda in attesa
    pos_c = sum(1 for c in curators if isinstance(c, dict) and c.get("reply_outcome") in ("positive_added", "needs_assets"))
    neg_c = sum(1 for c in curators if isinstance(c, dict) and c.get("reply_outcome") in ("rejected", "paid_pitch_scam"))
    pend_m = sum(1 for m in p_mails if isinstance(m, dict) and m.get("status") == "pending")
    pend_u = sum(1 for u in p_unsubs if isinstance(u, dict) and u.get("status") == "pending")
    pend_r = sum(1 for r in p_reps if isinstance(r, dict) and r.get("status") == "pending")
    pend_pl = sum(1 for pl in p_pl if isinstance(pl, dict) and pl.get("status") == "pending")
    pend_soc = sum(1 for sp in p_soc_props if isinstance(sp, dict) and sp.get("status") == "pending")
    lines.append(
        f"\n<b>🎧 CRM Curatori &amp; Community</b>\n"
        f"• Curatori: <b>{len(curators)}</b> totali ({pos_c} positivi/asset, {neg_c} rifiuti/pay-to-play)\n"
        f"• In attesa su Telegram: <b>{pend_m}</b> email, <b>{pend_r}</b> risposte SMM, <b>{pend_pl}</b> playlist, <b>{pend_soc}</b> social, <b>{pend_u}</b> unsub (<b>{len(yt_hist)}</b> audit YT applicati)"
    )

    # 4) Abbonamenti & scadenze
    active_subs = [s for s in subs if isinstance(s, dict) and s.get("status") == "active"]
    tot_m = round(sum(_sub_monthly_eur(s) for s in active_subs), 2)
    tot_y = round(tot_m * 12.0, 2)
    next_subs = sorted(active_subs, key=lambda x: x.get("next_renewal_date") or "9999-12-31")[:2]
    next_txt = ", ".join(
        f"{html.escape(str(s.get('service', ''))[:22])} ({html.escape(str(s.get('next_renewal_date', 'N/D')))})"
        for s in next_subs
    ) or "nessuna"
    lines.append(
        f"\n<b>💶 Abbonamenti Attivi ({len(active_subs)})</b>\n"
        f"• Stima: <b>~{tot_m:.2f} €/mese</b> (~{tot_y:.2f} €/anno)\n"
        f"• Prossime scadenze: <code>{next_txt}</code>"
    )


    # 5) Consumi & Costi AI (ultimi 7 giorni)
    ai_logs = _load_json(AI_USAGE_LOG_FILE, [])
    if isinstance(ai_logs, list) and ai_logs:
        now_dt = datetime.now(timezone.utc)
        eur_7, usd_7, tok_7, runs_7 = 0.0, 0.0, 0, 0
        for entry in ai_logs:
            if not isinstance(entry, dict):
                continue
            ts_raw = str(entry.get("timestamp") or "")
            try:
                dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if (now_dt - dt).total_seconds() <= 7 * 86400:
                    eur_7 += float(entry.get("cost_eur") or 0.0)
                    usd_7 += float(entry.get("cost_usd") or 0.0)
                    tok_7 += int(entry.get("total_tokens") or 0)
                    runs_7 += 1
            except ValueError:
                continue
        if runs_7 > 0:
            lines.append(
                f"\n<b>🤖 Consumi AI (7gg)</b>\n"
                f"• Run: <b>{runs_7}</b> | Token: <b>{tok_7:,}</b> | Stima: <b>~€{eur_7:.4f}</b> (${usd_7:.4f})"
            )

    out = []
    cur = 0
    for ln in lines:
        add = len(ln) + (1 if out else 0)
        if cur + add > 3900:
            break
        out.append(ln)
        cur += add
    return "\n".join(out)


def send_weekly_pulse_telegram(html_text: str):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": html_text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    r = requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json=payload, timeout=15)
    if not r.ok:
        payload.pop("parse_mode", None)
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json=payload, timeout=15)


def main():
    pulse_html = build_weekly_pulse_html()
    send_weekly_pulse_telegram(pulse_html)
    print("✅ Weekly Creator Pulse inviato su Telegram.")


if __name__ == "__main__":
    main()
