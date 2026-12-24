"""Comandi Telegram aggiuntivi del bot Vercel."""

from api.webhook_transport import guarded_call
from api.webhook_constants import contents_url
from api import channels
from api.opencode_commands import handle_review_command
from collections import Counter
import base64
import html
import json
import time
import requests
from concurrent.futures import ThreadPoolExecutor
import threading
from requests.adapters import HTTPAdapter

try:
    from core_utils import clip_text
except Exception:  # pragma: no cover - fallback per deploy Vercel isolato
    def clip_text(text, limit: int) -> str:
        s = " ".join(str(text or "").split())
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            return s
        if limit <= 0:
            return ""
        if len(s) <= limit:
            return s
        if limit == 1:
            return "…"
        return s[: limit - 1] + "…"

_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=16, pool_maxsize=16)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)
_HTTP_SESSION.mount("http://", _HTTP_ADAPTER)
_CACHE_LOCK = threading.Lock()


def _is_mock_obj(fn) -> bool:
    mod = str(getattr(fn, "__module__", "") or "")
    return mod.startswith("unittest.mock") or hasattr(fn, "assert_called")


def _http_get(url, **kwargs):
    if _is_mock_obj(requests.get):
        return requests.get(url, **kwargs)
    return guarded_call(_HTTP_SESSION.get, url, kwargs)


def _http_post(url, **kwargs):
    if _is_mock_obj(requests.post):
        return requests.post(url, **kwargs)
    return guarded_call(_HTTP_SESSION.post, url, kwargs)


def _gh_read_json_many(owner, repo, specs, gh_headers, max_workers: int = 6):
    """Legge piu file JSON da GitHub in parallelo (in sequenza se _gh_read_json e mockato nei test)."""
    if not specs:
        return []
    if len(specs) == 1 or _is_mock_obj(_gh_read_json):
        return [_gh_read_json(owner, repo, fname, gh_headers, default) for fname, default in specs]

    workers = max(1, min(int(max_workers), len(specs)))
    results = [None] * len(specs)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        fut_map = {
            ex.submit(_gh_read_json, owner, repo, fname, gh_headers, default): idx
            for idx, (fname, default) in enumerate(specs)
        }
        for fut, idx in fut_map.items():
            _, default = specs[idx]
            try:
                results[idx] = fut.result()
            except Exception:
                results[idx] = default
    return results



_CACHE_TTL_SEC = 20.0
_READ_CACHE: dict[tuple[str, str, str], tuple[float, object]] = {}


def clear_read_cache():
    with _CACHE_LOCK:
        _READ_CACHE.clear()


def _gh_read_json(owner, repo, path, gh_headers, default):
    key = (owner, repo, path)
    now = time.monotonic()
    cached = _READ_CACHE.get(key)
    if cached and (now - cached[0]) < _CACHE_TTL_SEC:
        return cached[1]
    url = contents_url(path, owner, repo)
    try:
        r = _http_get(url, headers=gh_headers, timeout=10)
        if r.status_code != 200:
            return default
        data = r.json()
        raw = base64.b64decode(data["content"]).decode("utf-8")
        parsed = json.loads(raw)
        _READ_CACHE[key] = (now, parsed)
        return parsed
    except Exception:
        return default


def _gh_dispatch(owner, repo, workflow_file, gh_headers, inputs=None):
    url = f"https://api.github.com/repos/{owner}/{repo}/actions/workflows/{workflow_file}/dispatches"
    payload = {"ref": "main"}
    if inputs:
        payload["inputs"] = inputs
    r = _http_post(url, headers=gh_headers, json=payload, timeout=10)
    return r.status_code == 204, r.status_code


def _count_pending(obj):
    if isinstance(obj, list):
        return sum(1 for x in obj if not isinstance(x, dict) or x.get("status", "pending") in ("pending", "proposed"))
    if isinstance(obj, dict):
        return sum(1 for v in obj.values() if not isinstance(v, dict) or v.get("status", "pending") in ("pending", "proposed"))
    return 0


def _gh_put_json(owner, repo, path, gh_headers, items, sha, commit_msg):
    url = contents_url(path, owner, repo)
    encoded = base64.b64encode(json.dumps(items, indent=2, ensure_ascii=False).encode("utf-8")).decode("utf-8")
    r = requests.put(
        url,
        headers=gh_headers,
        json={"message": commit_msg, "content": encoded, "sha": sha, "branch": "main"},
        timeout=15,
    )
    if r.status_code in (200, 201):
        clear_read_cache()
        return True, r.status_code
    return False, r.status_code


def _gh_read_json_with_sha(owner, repo, path, gh_headers, default):
    url = contents_url(path, owner, repo)
    try:
        r = _http_get(url, headers=gh_headers, timeout=10)
        if r.status_code != 200:
            return default, None
        data = r.json()
        raw = base64.b64decode(data["content"]).decode("utf-8")
        return json.loads(raw), data.get("sha")
    except Exception:
        return default, None


def _gh_mutate_list_item(owner, repo, path, gh_headers, match_fn, new_status, commit_msg, retries=3):
    for attempt in range(retries):
        items, sha = _gh_read_json_with_sha(owner, repo, path, gh_headers, [])
        if not isinstance(items, list) or not sha:
            return None, False, 404
        found = None
        for it in items:
            if isinstance(it, dict) and match_fn(it):
                found = it
                break
        if found is None:
            return None, False, 404
        cur_st = str(found.get("status") or "pending")
        if cur_st not in ("pending", "proposed"):
            return found, True, 200
        found["status"] = new_status
        ok_put, code = _gh_put_json(owner, repo, path, gh_headers, items, sha, commit_msg)
        if ok_put:
            return found, False, code
        if code == 409 and attempt < retries - 1:
            time.sleep(0.5 * (attempt + 1))
            continue
        return found, False, code
    return None, False, 409


def _apply_ok_ko_decision(target_id: str, decision: str, owner: str, repo: str, gh_headers: dict, ctx: dict) -> str:
    tid = str(target_id or "").strip()
    if not tid:
        return "⚠️ Specifica un ID: es. <code>ok b123_vid1</code> oppure <code>ko b123_vid1</code>."

    is_ok = decision == "ok"

    def _try_yt():
        it, already, code = _gh_mutate_list_item(
            owner, repo, "yt_audit_proposals.json", gh_headers,
            lambda x: str(x.get("id") or x.get("proposal_id") or "") == tid,
            "approved_all" if is_ok else "rejected",
            f"{'Approve' if is_ok else 'Reject'} YT audit proposal {tid}",
        )
        if it is None:
            return None
        if already:
            return f"ℹ️ Proposta YT Audit <code>{html.escape(tid)}</code> già gestita (<code>{html.escape(str(it.get('status')))}</code>)."
        if code not in (200, 201):
            return f"❌ Errore salvataggio proposta YT Audit <code>{html.escape(tid)}</code> (HTTP {code})."
        if is_ok:
            disp_ok, disp_code = _gh_dispatch(
                owner, repo, "apply_yt_audit.yml", gh_headers,
                inputs={"target_id": tid, "apply_mode": "all"},
            )
            if disp_ok:
                return f"✅ <b>OK applicato</b> su YT Audit <code>{html.escape(tid)}</code> — workflow <code>apply_yt_audit.yml</code> avviato."
            return f"✅ Stato impostato su <code>approved_all</code> per <code>{html.escape(tid)}</code>, ma dispatch fallito (HTTP {disp_code})."
        return f"🗑️ <b>KO applicato</b>: proposta YT Audit <code>{html.escape(tid)}</code> scartata (<code>rejected</code>)."

    def _try_sch():
        it, already, code = _gh_mutate_list_item(
            owner, repo, "yt_schedule_proposals.json", gh_headers,
            lambda x: str(x.get("id") or "") == tid,
            "approved" if is_ok else "ignored",
            f"{'Approve' if is_ok else 'Ignore'} YT schedule proposal {tid}",
        )
        if it is None:
            return None
        if already:
            return f"ℹ️ Proposta programmazione <code>{html.escape(tid)}</code> già gestita."
        if code not in (200, 201):
            return f"❌ Errore salvataggio proposta programmazione <code>{html.escape(tid)}</code> (HTTP {code})."
        if is_ok:
            disp_ok, disp_code = _gh_dispatch(
                owner, repo, "apply_yt_schedule.yml", gh_headers,
                inputs={"proposal_id": tid},
            )
            if disp_ok:
                return f"✅ <b>OK applicato</b> su Programmazione <code>{html.escape(tid)}</code> — workflow <code>apply_yt_schedule.yml</code> avviato."
            return f"✅ Stato impostato su <code>approved</code> per <code>{html.escape(tid)}</code>, ma dispatch fallito (HTTP {disp_code})."
        return f"🗑️ <b>KO applicato</b>: proposta programmazione <code>{html.escape(tid)}</code> scartata (<code>ignored</code>)."

    def _try_pl():
        it, already, code = _gh_mutate_list_item(
            owner, repo, "yt_playlist_proposals.json", gh_headers,
            lambda x: str(x.get("id") or x.get("proposal_id") or "") == tid,
            "approved" if is_ok else "ignored",
            f"{'Approve' if is_ok else 'Ignore'} YT playlist proposal {tid}",
        )
        if it is None:
            return None
        if already:
            return f"ℹ️ Proposta playlist <code>{html.escape(tid)}</code> già gestita."
        if code not in (200, 201):
            return f"❌ Errore salvataggio proposta playlist <code>{html.escape(tid)}</code> (HTTP {code})."
        if is_ok:
            disp_ok, disp_code = _gh_dispatch(
                owner, repo, "apply_yt_playlist.yml", gh_headers,
                inputs={"proposal_id": tid},
            )
            if disp_ok:
                return f"✅ <b>OK applicato</b> su Playlist <code>{html.escape(tid)}</code> — workflow <code>apply_yt_playlist.yml</code> avviato."
            return f"✅ Stato impostato su <code>approved</code> per <code>{html.escape(tid)}</code>, ma dispatch fallito (HTTP {disp_code})."
        return f"🗑️ <b>KO applicato</b>: proposta playlist <code>{html.escape(tid)}</code> scartata (<code>ignored</code>)."

    def _try_social():
        it, already, code = _gh_mutate_list_item(
            owner, repo, "social_audit_proposals.json", gh_headers,
            lambda x: str(x.get("id") or "") == tid,
            "approved" if is_ok else "rejected",
            f"{'Approve' if is_ok else 'Reject'} social audit proposal {tid}",
        )
        if it is None:
            return None
        if already:
            return f"ℹ️ Proposta Social Audit <code>{html.escape(tid)}</code> già gestita."
        if code not in (200, 201):
            return f"❌ Errore salvataggio proposta Social Audit <code>{html.escape(tid)}</code> (HTTP {code})."
        if is_ok:
            disp_ok, disp_code = _gh_dispatch(
                owner, repo, "apply_social_audit.yml", gh_headers,
                inputs={"proposal_id": tid},
            )
            if disp_ok:
                return f"✅ <b>OK applicato</b> su Social Audit <code>{html.escape(tid)}</code> — workflow <code>apply_social_audit.yml</code> avviato."
            return f"✅ Stato impostato su <code>approved</code> per <code>{html.escape(tid)}</code>, ma dispatch fallito (HTTP {disp_code})."
        return f"🗑️ <b>KO applicato</b>: proposta Social Audit <code>{html.escape(tid)}</code> scartata (<code>rejected</code>)."

    def _try_idea():
        it, already, code = _gh_mutate_list_item(
            owner, repo, "history.json", gh_headers,
            lambda x: str(x.get("id") or "") == tid,
            "approved" if is_ok else "rejected",
            f"{'Approve' if is_ok else 'Reject'} idea {tid}",
        )
        if it is None:
            return None
        if already:
            return f"ℹ️ Idea <code>{html.escape(tid)}</code> già gestita."
        if code not in (200, 201):
            return f"❌ Errore salvataggio idea <code>{html.escape(tid)}</code> (HTTP {code})."
        if is_ok:
            ch = str(it.get("channel") or "").lower()
            if "traduz" in ch or "translat" in ch:
                g_ok, g_det = ctx["trigger_grok_translation"](it)
                return f"✅ <b>OK applicato</b> su idea <code>{html.escape(tid)}</code> — Grok: {html.escape(str(g_det))} (ok={g_ok})."
            m_ok, art = ctx["trigger_music_workflow"](it)
            if m_ok:
                return f"✅ <b>OK applicato</b> su idea <code>{html.escape(tid)}</code> — workflow musicale avviato ({html.escape(str(art))})."
            return f"✅ Idea <code>{html.escape(tid)}</code> approvata, ma avvio workflow fallito."
        return f"🗑️ <b>KO applicato</b>: idea <code>{html.escape(tid)}</code> scartata (<code>rejected</code>)."

    def _try_unsub():
        it, already, code = _gh_mutate_list_item(
            owner, repo, "pending_unsubscribes.json", gh_headers,
            lambda x: str(x.get("id") or "") == tid,
            "approved" if is_ok else "kept",
            f"{'Approve' if is_ok else 'Keep'} unsubscribe {tid}",
        )
        if it is None:
            return None
        if already:
            return f"ℹ️ Disiscrizione <code>{html.escape(tid)}</code> già gestita."
        if code not in (200, 201):
            return f"❌ Errore salvataggio disiscrizione <code>{html.escape(tid)}</code> (HTTP {code})."
        if is_ok:
            disp_ok, disp_code = _gh_dispatch(
                owner, repo, "unsubscribe_service.yml", gh_headers,
                inputs={"unsub_id": tid},
            )
            if disp_ok:
                return f"✅ <b>OK applicato</b> su disiscrizione <code>{html.escape(tid)}</code> — workflow <code>unsubscribe_service.yml</code> avviato."
            return f"✅ Disiscrizione <code>{html.escape(tid)}</code> approvata, ma dispatch fallito (HTTP {disp_code})."
        return f"🗑️ <b>KO applicato</b>: disiscrizione <code>{html.escape(tid)}</code> scartata/mantenuta (<code>kept</code>)."

    def _try_mail():
        it, already, code = _gh_mutate_list_item(
            owner, repo, "pending_emails.json", gh_headers,
            lambda x: str(x.get("id") or "") == tid,
            "approved" if is_ok else "discarded",
            f"{'Approve' if is_ok else 'Discard'} mail {tid}",
        )
        if it is None:
            return None
        if already:
            return f"ℹ️ Email <code>{html.escape(tid)}</code> già gestita."
        if code not in (200, 201):
            return f"❌ Errore salvataggio email <code>{html.escape(tid)}</code> (HTTP {code})."
        if is_ok:
            disp_ok, disp_code = _gh_dispatch(
                owner, repo, "send_curator_email.yml", gh_headers,
                inputs={"mail_id": tid},
            )
            if disp_ok:
                return f"✅ <b>OK applicato</b> su email <code>{html.escape(tid)}</code> — workflow <code>send_curator_email.yml</code> avviato."
            return f"✅ Email <code>{html.escape(tid)}</code> approvata, ma dispatch fallito (HTTP {disp_code})."
        return f"🗑️ <b>KO applicato</b>: email <code>{html.escape(tid)}</code> scartata (<code>discarded</code>)."

    handlers = {
        "yt": _try_yt,
        "pl": _try_pl,
        "sch": _try_sch,
        "social": _try_social,
        "idea": _try_idea,
        "unsub": _try_unsub,
        "mail": _try_mail,
    }
    low_id = tid.lower()
    if low_id.startswith(("m_", "r_", "f_")):
        order = ("mail", "yt", "pl", "social", "idea", "unsub")
    elif low_id.startswith("u_"):
        order = ("unsub", "mail", "yt", "pl", "social", "idea")
    elif low_id.startswith("sch_"):
        order = ("sch", "yt", "pl", "social", "idea", "unsub", "mail")
    elif low_id.startswith("pl_"):
        order = ("pl", "sch", "yt", "social", "idea", "unsub", "mail")
    elif low_id.startswith("sa"):
        order = ("social", "yt", "pl", "idea", "unsub", "mail")
    elif low_id.startswith(("ch_", "b")):
        order = ("yt", "pl", "social", "idea", "unsub", "mail")
    elif low_id.startswith(("idea_", "cmd_", "manual_")) or (low_id[:1].isdigit() and "_" in low_id):
        order = ("idea", "yt", "pl", "social", "unsub", "mail")
    else:
        order = ("yt", "sch", "pl", "social", "idea", "unsub", "mail")

    for k in order:
        out = handlers[k]()
        if out is not None:
            return out

    return f"❓ Nessuna proposta trovata con ID <code>{html.escape(tid)}</code>."


def _short_txt(val, limit=75):
    return clip_text(val, limit)


def _summarize_pending_item(kind: str, item: dict) -> str:
    if kind == "yt" and item.get("kind") == "channel_meta":
        prop = item.get("proposed") if isinstance(item.get("proposed"), dict) else {}
        cur = item.get("current") if isinstance(item.get("current"), dict) else {}
        ch_name = _short_txt(cur.get("title") or item.get("channel") or "canale", 30)
        sc = cur.get("seo_score", "?")
        n_kw = len(prop.get("new_keywords") or [])
        lang = f"{prop.get('default_language') or '-'}/{prop.get('country') or '-'}"
        rat = _short_txt(prop.get("rationale") or "", 70)
        parts = [
            f"🏛️ Canale <b>{html.escape(ch_name)}</b> (SEO {html.escape(str(sc))}/100) → "
            f"nuova desc, {n_kw} keyword, lang/paese <code>{html.escape(lang)}</code>"
        ]
        if rat:
            parts.append(f"    <i>Motivo:</i> {html.escape(rat)}")
        return "\n".join(parts)

    if kind == "yt":
        prop = item.get("proposed") if isinstance(item.get("proposed"), dict) else {}
        cur = item.get("current") if isinstance(item.get("current"), dict) else {}
        old_t = _short_txt(cur.get("title") or item.get("video_id") or "", 40)
        new_t = _short_txt(prop.get("new_title") or old_t, 55)
        n_tags = len(prop.get("new_tags") or [])
        lang = f"{prop.get('default_language') or '-'}/{prop.get('default_audio_language') or '-'}"
        cat = str(prop.get("category_id") or "10")
        cov = " + nuova cover" if prop.get("suggest_new_thumbnail") else " (no nuova cover)"
        sched_s = f" | 📅 Privato→Programmato ({prop['publish_label']})" if prop.get("publish_label") else ""
        rat = _short_txt(prop.get("rationale") or "", 70)
        parts = [
            f"Titolo: <i>{html.escape(old_t)}</i> → <b>{html.escape(new_t)}</b> | "
            f"cat <code>{html.escape(cat)}</code>, lang <code>{html.escape(lang)}</code>, {n_tags} tag{html.escape(cov)}{html.escape(sched_s)}"
        ]
        if rat:
            parts.append(f"    <i>Motivo:</i> {html.escape(rat)}")
        return "\n".join(parts)

    if kind == "sch":
        items = item.get("items") if isinstance(item.get("items"), list) else []
        art = _short_txt(item.get("artist") or item.get("channel") or "-", 24)
        first_lbl = items[0].get("proposed_label", "-") if items else "-"
        return f"⏰ Programmazione <b>{html.escape(art)}</b>: <b>{len(items)}</b> video privati (≥24h, 1° slot: <code>{html.escape(str(first_lbl))}</code>)"

    if kind == "pl":
        plan = item.get("plan") if isinstance(item.get("plan"), dict) else {}
        n_new = len(plan.get("new_playlists") or [])
        n_add = sum(len(a.get("video_ids") or []) for a in (plan.get("add_to_existing") or []))
        n_rem = len(plan.get("remove_from_existing") or [])
        rat = _short_txt(plan.get("rationale") or "", 85)
        parts = [f"Crea <b>{n_new}</b> playlist, aggiunge <b>+{n_add}</b> video, rimuove <b>-{n_rem}</b> video"]
        if rat:
            parts.append(f"    <i>Piano:</i> {html.escape(rat)}")
        return "\n".join(parts)

    if kind == "idea":
        title = _short_txt(item.get("title") or item.get("id"), 48)
        genre = _short_txt(item.get("genre") or "-", 24)
        mkt = _short_txt(item.get("market") or "-", 18)
        ch = _short_txt(item.get("channel") or "-", 22)
        summ = _short_txt(item.get("summary") or "", 75)
        parts = [f"Brano <b>{html.escape(title)}</b> ({html.escape(ch)}) • <code>{html.escape(genre)}</code> [{html.escape(mkt)}]"]
        if summ:
            parts.append(f"    <i>Spunto:</i> {html.escape(summ)}")
        return "\n".join(parts)

    if kind == "unsub":
        snd = _short_txt(item.get("sender_name") or item.get("sender_email") or "", 38)
        acc = _short_txt(item.get("account") or "", 28)
        rsn = _short_txt(item.get("reason") or "", 75)
        return "\n".join([
            f"Mittente <b>{html.escape(snd)}</b> su <code>{html.escape(acc)}</code>",
            f"    <i>Dettaglio:</i> {html.escape(rsn)}",
        ])

    if kind == "social":
        plat = str(item.get("platform") or "").upper()
        art = _short_txt(item.get("artist") or item.get("channel") or "", 24)
        prop = item.get("proposed") if isinstance(item.get("proposed"), dict) else {}
        cur = item.get("current") if isinstance(item.get("current"), dict) else {}
        hook = _short_txt(prop.get("hook_preview") or prop.get("new_caption") or "", 65)
        sc = cur.get("seo_score", "?")
        return f"📱 [Auto Buffer] {html.escape(plat)} ({html.escape(art)}) SEO {html.escape(str(sc))}/100 → <b>{html.escape(hook)}</b>"

    if kind == "mail":
        to_e = _short_txt(item.get("to_email") or item.get("curator_name") or "", 36)
        pl_n = _short_txt(item.get("playlist_name") or "", 28)
        subj = _short_txt(item.get("subject") or "", 65)
        return "\n".join([
            f"A <b>{html.escape(to_e)}</b> (pl: <i>{html.escape(pl_n)}</i>)",
            f"    <i>Oggetto:</i> {html.escape(subj)}",
        ])

    return html.escape(_short_txt(str(item), 80))


def handle_extra_command(text, chat_id, ctx):
    """
    Ritorna True se il comando è stato gestito, False altrimenti.
    ctx contiene: owner, repo, gh_headers, tg_post, trigger_music_workflow, trigger_grok_translation.
    """
    parts = text.strip().split(maxsplit=1)
    if not parts:
        return False
    cmd = parts[0].split("@")[0].lower()
    if cmd.startswith("/") and cmd[1:] in ("ok", "ko"):
        cmd = cmd[1:]
    arg = parts[1].strip() if len(parts) > 1 else ""

    owner = ctx["owner"]
    repo = ctx["repo"]
    gh_headers = ctx["gh_headers"]
    tg_post = ctx["tg_post"]

    # 1) /pending
    if cmd in ("/scheduled", "/programmati"):
        url = f"https://api.github.com/repos/{owner}/{repo}/actions/workflows/scheduled_posts_audit.yml/dispatches"
        r = requests.post(url, headers=gh_headers, json={"ref": "main"}, timeout=10)
        if r.status_code == 204:
            tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": "📅 <b>Verifica post programmati avviata!</b>\nControllo Instagram, TikTok e YouTube e ti invio le schede con i pulsanti Riprogramma / OK.",
                "parse_mode": "HTML",
            })
        else:
            tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": f"❌ Errore avvio verifica programmati (HTTP {r.status_code}).",
            })
        return True

    if cmd == "/pending":
        history, yt_audit, emails, unsubs, yt_pl, social_aud, yt_sch = _gh_read_json_many(owner, repo, [("history.json", []), ("yt_audit_proposals.json", []), ("pending_emails.json", []), ("pending_unsubscribes.json", []), ("yt_playlist_proposals.json", []), ("social_audit_proposals.json", []), ("yt_schedule_proposals.json", [])], gh_headers)

        history = history if isinstance(history, list) else []
        yt_audit = yt_audit if isinstance(yt_audit, list) else []
        emails = emails if isinstance(emails, list) else []
        unsubs = unsubs if isinstance(unsubs, list) else []
        yt_pl = yt_pl if isinstance(yt_pl, list) else []
        social_aud = social_aud if isinstance(social_aud, list) else []
        yt_sch = yt_sch if isinstance(yt_sch, list) else []

        n_ideas = sum(1 for h in history if isinstance(h, dict) and h.get("status") == "proposed")
        n_audit = _count_pending(yt_audit)
        n_pl = _count_pending(yt_pl)
        n_emails = _count_pending(emails)
        n_unsubs = _count_pending(unsubs)
        n_social = _count_pending(social_aud)
        n_sch = _count_pending(yt_sch)
        tot = n_ideas + n_audit + n_pl + n_emails + n_unsubs + n_social + n_sch

        audit_statuses = Counter(
            str(x.get("status") or "pending") for x in yt_audit if isinstance(x, dict)
        )
        audit_channels = Counter(
            str(x.get("channel") or "n/d")
            for x in yt_audit
            if isinstance(x, dict) and str(x.get("status") or "pending") == "pending"
        )

        lines = [
            f"📥 <b>Elementi in attesa ({tot})</b>",
            "",
            f"💡 Idee brani da approvare: <b>{n_ideas}</b>",
            f"📺 Proposte YouTube Audit: <b>{n_audit}</b>",
            f"📂 Proposte Playlist YouTube: <b>{n_pl}</b>",
            f"⏰ Proposte Programmazione Privati: <b>{n_sch}</b>",
            f"📱 Proposte Social Audit (IG/TikTok): <b>{n_social}</b>",
            f"✉️ Email curatori in sospeso: <b>{n_emails}</b>",
            f"🧹 Disiscrizioni in sospeso: <b>{n_unsubs}</b>",
            "",
            "📊 <b>Dettaglio analitico</b>",
            f"• YT Audit stati: {html.escape(', '.join(f'{k}={v}' for k, v in sorted(audit_statuses.items())) or 'nessuno')}",
        ]

        if audit_channels:
            ch_txt = ", ".join(f"{k}={v}" for k, v in sorted(audit_channels.items()))
            lines.append(f"• YT Audit pending per canale: {html.escape(ch_txt)}")

        lines.append("")
        lines.append("🔎 <b>Dettaglio puntuale</b>")

        no_decision = []
        shown = 0
        max_detail = 12

        for it in yt_audit:
            if not isinstance(it, dict):
                continue
            st = str(it.get("status") or "pending")
            if st == "pending" or st.startswith("approved"):
                pid = html.escape(str(it.get("id") or it.get("proposal_id") or "?"))
                ch = html.escape(str(it.get("channel") or "-"))
                bid = html.escape(str(it.get("batch_id") or "-"))
                vid = html.escape(str(it.get("video_id") or "-"))
                if shown < max_detail:
                    lines.append(f"• [<code>{html.escape(st)}</code>] <code>{pid}</code> (ch=<code>{ch}</code>, batch=<code>{bid}</code>, vid=<code>{vid}</code>)")
                    shown += 1
                if st == "pending":
                    no_decision.append(f"  - <code>{pid}</code> [YT_AUDIT ch=<code>{ch}</code>] → <code>ok {pid}</code> / <code>ko {pid}</code>")

        for it in yt_sch:
            if not isinstance(it, dict):
                continue
            st = str(it.get("status") or "pending")
            if st == "pending" or st.startswith("approved"):
                sid = html.escape(str(it.get("id") or "?"))
                ch = html.escape(str(it.get("channel") or "-"))
                n_v = len(it.get("items") or [])
                if shown < max_detail:
                    lines.append(f"• [YT_SCH <code>{html.escape(st)}</code>] <code>{sid}</code> (ch=<code>{ch}</code>, {n_v} video)")
                    shown += 1
                if st == "pending":
                    no_decision.append(f"  - <code>{sid}</code> [YT_SCH ch=<code>{ch}</code>] → <code>ok {sid}</code> / <code>ko {sid}</code>")

        for it in yt_pl:
            if not isinstance(it, dict):
                continue
            st = str(it.get("status") or "pending")
            if st == "pending" or st.startswith("approved"):
                pid = html.escape(str(it.get("id") or it.get("proposal_id") or "?"))
                ch = html.escape(str(it.get("channel") or "-"))
                if shown < max_detail:
                    lines.append(f"• [YT_PL <code>{html.escape(st)}</code>] <code>{pid}</code> (ch=<code>{ch}</code>)")
                    shown += 1
                if st == "pending":
                    no_decision.append(f"  - <code>{pid}</code> [YT_PL ch=<code>{ch}</code>] → <code>ok {pid}</code> / <code>ko {pid}</code>")

        for it in social_aud:
            if not isinstance(it, dict):
                continue
            st = str(it.get("status") or "pending")
            if st == "pending" or st.startswith("approved"):
                sid = html.escape(str(it.get("id") or "?"))
                plat = html.escape(str(it.get("platform") or "-"))
                ch = html.escape(str(it.get("channel") or "-"))
                if shown < max_detail:
                    lines.append(f"• [SOCIAL <code>{html.escape(st)}</code>] <code>{sid}</code> ({plat}/{ch})")
                    shown += 1
                if st == "pending":
                    no_decision.append(f"  - <code>{sid}</code> [SOCIAL {plat}] → <code>ok {sid}</code> / <code>ko {sid}</code>")

        for idx, h in enumerate(history):
            if isinstance(h, dict) and h.get("status") == "proposed":
                idea_id = html.escape(str(h.get("id") or f"idea_{idx}"))
                title = html.escape(str(h.get("title") or idea_id)[:45])
                ch = html.escape(str(h.get("channel") or "-"))
                if shown < max_detail:
                    lines.append(f"• [IDEA proposed] <b>{title}</b> (<code>{idea_id}</code>, ch=<code>{ch}</code>)")
                    shown += 1
                no_decision.append(f"  - <b>{title}</b> [IDEA] → <code>ok {idea_id}</code> / <code>ko {idea_id}</code>")

        for it in unsubs:
            if isinstance(it, dict) and str(it.get("status") or "pending") == "pending":
                uid = html.escape(str(it.get("id") or it.get("sender_email") or "?")[:45])
                if shown < max_detail:
                    lines.append(f"• [UNSUB pending] <code>{uid}</code>")
                    shown += 1
                no_decision.append(f"  - <code>{uid}</code> [UNSUB] → <code>ok {uid}</code> / <code>ko {uid}</code>")

        for it in emails:
            if isinstance(it, dict) and str(it.get("status") or "pending") == "pending":
                eid = html.escape(str(it.get("id") or it.get("subject") or "?")[:45])
                if shown < max_detail:
                    lines.append(f"• [MAIL pending] <code>{eid}</code>")
                    shown += 1
                no_decision.append(f"  - <code>{eid}</code> [MAIL] → <code>ok {eid}</code> / <code>ko {eid}</code>")

        if shown == 0:
            lines.append("• Nessuna voce aperta in dettaglio.")

        btn_rows = []
        preview_blocks = []
        collected_btns = 0
        max_btn_rows = 6

        candidates_queue = []
        for it in yt_audit:
            if isinstance(it, dict) and str(it.get("status") or "pending") == "pending":
                rid = str(it.get("id") or it.get("proposal_id") or "").strip()
                if rid:
                    candidates_queue.append(("yt", rid, it.get("id") or rid, it))

        for it in yt_sch:
            if isinstance(it, dict) and str(it.get("status") or "pending") == "pending":
                rid = str(it.get("id") or "").strip()
                if rid:
                    candidates_queue.append(("sch", rid, f"sch-{str(it.get('channel') or '')[:4]}", it))

        for it in yt_pl:
            if isinstance(it, dict) and str(it.get("status") or "pending") == "pending":
                rid = str(it.get("id") or it.get("proposal_id") or "").strip()
                if rid:
                    candidates_queue.append(("pl", rid, it.get("id") or rid, it))

        for it in social_aud:
            if isinstance(it, dict) and str(it.get("status") or "pending") == "pending":
                rid = str(it.get("id") or "").strip()
                if rid:
                    candidates_queue.append(("social", rid, f"{str(it.get('platform') or 'soc')[:2]}-{rid[-8:]}", it))

        for idx, h in enumerate(history):
            if isinstance(h, dict) and h.get("status") == "proposed":
                rid = str(h.get("id") or "").strip()
                if rid:
                    candidates_queue.append(("idea", rid, str(h.get("title") or rid)[:14], h))

        for it in unsubs:
            if isinstance(it, dict) and str(it.get("status") or "pending") == "pending":
                rid = str(it.get("id") or "").strip()
                if rid:
                    candidates_queue.append(("unsub", rid, it.get("sender_name") or rid, it))

        for it in emails:
            if isinstance(it, dict) and str(it.get("status") or "pending") == "pending":
                rid = str(it.get("id") or "").strip()
                if rid:
                    candidates_queue.append(("mail", rid, it.get("curator_name") or it.get("to_email") or rid, it))

        for knd, raw_id, lbl_src, raw_item in candidates_queue:
            if collected_btns >= max_btn_rows:
                break
            cb_ok = f"pend_ok:{knd}:{raw_id}"
            cb_ko = f"pend_ko:{knd}:{raw_id}"
            if len(cb_ok.encode("utf-8")) <= 64 and len(cb_ko.encode("utf-8")) <= 64:
                short_lbl = _short_txt(lbl_src, 14)
                summary_line = _summarize_pending_item(knd, raw_item)
                preview_blocks.append(
                    f"• <code>{html.escape(raw_id)}</code>: {summary_line}\n"
                    f"  ↳ <b>OK {html.escape(short_lbl)}</b> applica | <b>KO {html.escape(short_lbl)}</b> scarta"
                )
                btn_rows.append([
                    {"text": f"✅ OK {short_lbl}", "callback_data": cb_ok},
                    {"text": f"❌ KO {short_lbl}", "callback_data": cb_ko},
                ])
                collected_btns += 1

        if preview_blocks:
            lines.append("")
            lines.append("📝 <b>Riepilogo modifiche prima dei pulsanti</b>")
            lines.extend(preview_blocks)

        if no_decision:
            lines.append("")
            lines.append(f"⚠️ <b>Proposte senza OK/KO ({len(no_decision)})</b> — usa i pulsanti sotto o scrivi <b>OK</b> / <b>KO</b>:")
            lines.extend(no_decision[:10])

        safe_lines = []
        cur_len = 0
        for ln in lines:
            add_len = len(ln) + (1 if safe_lines else 0)
            if cur_len + add_len > 3900:
                break
            safe_lines.append(ln)
            cur_len += add_len

        payload_msg = {"chat_id": chat_id, "text": "\n".join(safe_lines), "parse_mode": "HTML"}
        if btn_rows:
            payload_msg["reply_markup"] = {"inline_keyboard": btn_rows}
        tg_post("sendMessage", payload_msg)
        return True

    # 2) /genera canale | genere | prompt [| mercato]  OPPURE  /genera canale prompt (rapido mobile)
    if cmd == "/genera":
        channel_raw, genre, prompt_text, market = "", "", "", "Italian"
        if "|" in arg:
            fields = [f.strip() for f in arg.split("|") if f.strip()]
            if len(fields) >= 3:
                channel_raw, genre, prompt_text = fields[0], fields[1], fields[2]
                market = fields[3] if len(fields) >= 4 else "Italian"
        else:
            quick = arg.split(maxsplit=1)
            if len(quick) == 2 and (quick[0].lower() in ("traduzione", "traduzioni", "translation") or channels.key(quick[0], "") != ""):
                channel_raw = quick[0].lower()
                prompt_text = quick[1].strip()
                if channels.is_b(channel_raw):
                    genre = "Brazilian Phonk"
                elif "traduz" in channel_raw or "translat" in channel_raw:
                    genre = "Pop / Dance"
                else:
                    genre = "Eurodance / Meme Dance"

        if not (channel_raw and genre and prompt_text):
            usage = (
                "⚡ <b>Uso /genera:</b>\n"
                "• Rapido: <code>/genera channel_b Meme Enrico Papi</code>\n"
                "• Rapido: <code>/genera channel_a Summer Drop</code>\n"
                "• Rapido: <code>/genera traduzione Hit X in Italiano</code>\n"
                "• Avanzato: <code>/genera canale | genere | prompt [| mercato]</code>"
            )
            from api.genera_wizard import build_genera_channel_keyboard
            tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": usage + "\n\n👇 <b>Oppure usa il Wizard guidato 1-tap:</b>",
                "parse_mode": "HTML",
                "reply_markup": build_genera_channel_keyboard(),
            })
            return True

        is_trans = "traduz" in channel_raw.lower() or "translat" in channel_raw.lower()
        idea = {
            "id": f"cmd_{int(time.time())}",
            "channel": f"{channels.A()} (Traduzioni)" if is_trans else channel_raw,
            "title": prompt_text[:60],
            "genre": genre,
            "prompt": prompt_text,
            "market": market,
            "summary": f"Avviato manualmente via /genera ({channel_raw})",
        }

        if is_trans:
            ok, detail = ctx["trigger_grok_translation"](idea)
            if ok:
                msg = f"🤖 <b>Traduzione inviata a Grok Bot</b>\n🌍 Mercato: <b>{html.escape(market)}</b>\n📝 {html.escape(prompt_text[:120])}"
            else:
                msg = f"❌ Errore invio a Grok Bot: {html.escape(str(detail))}"
        else:
            ok, artist_name = ctx["trigger_music_workflow"](idea)
            if ok:
                msg = (
                    f"🚀 <b>Generazione avviata su GitHub Actions</b>\n"
                    f"🎤 Canale: <b>{html.escape(artist_name)}</b> | 🎵 {html.escape(genre)}\n"
                    f"📝 {html.escape(prompt_text[:120])}"
                )
            else:
                msg = "❌ Errore avvio workflow <code>run_agent.yml</code>."

        tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        return True

    # 3) /tracks [filtro_canale]
    if cmd == "/tracks":
        history = _gh_read_json(owner, repo, "history.json", gh_headers, [])
        tracks = [
            h for h in history
            if h.get("status") == "approved" or h.get("youtube_video_ids") or h.get("yt_stats")
        ]
        if arg:
            flt = arg.lower()
            tracks = [t for t in tracks if flt in str(t.get("channel", "")).lower()]

        recent = list(reversed(tracks[-7:]))
        if not recent:
            tg_post("sendMessage", {"chat_id": chat_id, "text": "🎵 Nessun brano generato trovato in history.json."})
            return True

        lines = ["🎵 <b>Ultimi brani generati</b>\n"]
        for t in recent:
            title = html.escape(str(t.get("title", "Senza titolo"))[:45])
            ch = html.escape(str(t.get("channel", "?")))
            ver = f"v{t['prompt_version']}" if t.get("prompt_version") else "v?"
            q = "🔥" if t.get("quality_rating") == "top" else ("👎" if t.get("quality_rating") == "low" else "—")
            yt = t.get("yt_stats", {})
            yt_str = f"👁 {yt.get('views', 0)} (score {yt.get('score', 0)})" if yt else "⏳ no stats"
            lines.append(f"• <b>{title}</b>\n  <i>{ch}</i> | {ver} | {q} | {yt_str}")

        tg_post("sendMessage", {"chat_id": chat_id, "text": "\n".join(lines), "parse_mode": "HTML"})
        return True

    # 4) /prompts
    if cmd == "/prompts":
        files = [
            ("🎵 Musica", "prompts.json"),
            ("✉️ Gmail", "gmail_prompts.json"),
            ("📺 YT Audit", "yt_audit_prompts.json"),
            ("📱 Social IG/TT", "social_audit_prompts.json"),
        ]
        lines = ["🧠 <b>Stato Prompt Auto-Optimizer</b>\n"]
        for label, fname in files:
            data = _gh_read_json(owner, repo, fname, gh_headers, None)
            if not data:
                lines.append(f"• <b>{label}</b> (<code>{fname}</code>): non presente")
                continue
            ver = data.get("version", 1)
            upd = html.escape(str(data.get("last_updated", "n/d")))
            has_rb = "sì" if data.get("previous_snapshot") else "no"
            n_rules = 0

            def _count_rules(node):
                nonlocal n_rules
                if isinstance(node, dict):
                    for k, v in node.items():
                        if k in ("previous_snapshot", "top_examples"):
                            continue
                        if isinstance(v, list) and all(isinstance(x, str) for x in v):
                            n_rules += len(v)
                        elif isinstance(v, dict):
                            _count_rules(v)

            _count_rules(data)
            lines.append(f"• <b>{label}</b>: <b>v{ver}</b> | {n_rules} regole | agg: {upd} | rollback: {has_rb}")

        tg_post("sendMessage", {"chat_id": chat_id, "text": "\n".join(lines), "parse_mode": "HTML"})
        return True

    # 5) /optimize
    if cmd == "/optimize":
        results = []
        for label, wf in [("Musica", "optimize_prompts.yml"), ("Gmail", "optimize_gmail_prompts.yml"), ("Tutti i Flussi", "evolve_all_prompts.yml")]:
            ok, code = _gh_dispatch(owner, repo, wf, gh_headers)
            if ok:
                results.append(f"✅ <b>{label}</b> (<code>{wf}</code>): avviato")
            elif code == 404:
                results.append(f"⏭️ <b>{label}</b> (<code>{wf}</code>): workflow non presente")
            else:
                results.append(f"❌ <b>{label}</b> (<code>{wf}</code>): errore HTTP {code}")

        tg_post("sendMessage", {"chat_id": chat_id, "text": "⚙️ <b>Avvio Auto-Optimizer</b>\n\n" + "\n".join(results), "parse_mode": "HTML"})
        return True

    # 6) /ytplaylists
    if cmd == "/ytplaylists":
        ok, code = _gh_dispatch(owner, repo, "yt_playlist_audit.yml", gh_headers)
        if ok:
            msg = "📂 <b>Audit Playlist YouTube avviato!</b>\nRiceverai le proposte su Telegram con il pulsante di approvazione."
        else:
            msg = f"❌ Errore avvio /ytplaylists (HTTP {code})."
        tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        return True

    # 6b) /ytschedule (alias /schedule)
    if cmd in ("/ytschedule", "/schedule"):
        ok, code = _gh_dispatch(owner, repo, "yt_schedule_audit.yml", gh_headers, inputs=({"notify_if_empty": "true", "force_schedule": "true"} if any(k in arg.lower() for k in ("force", "forza", "auto", "subito")) else {"notify_if_empty": "true"}))
        if ok:
            msg = f"⏰ <b>Verifica video privati avviata!</b>\nSto controllando {channels.B()} e {channels.A()} per proporre una programmazione con almeno <b>24 ore</b> di distanza tra un video e l'altro."
        else:
            msg = f"❌ Errore avvio /ytschedule (HTTP {code})."
        tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        return True

    # 7) /socialaudit
    # /ytcheck — avvia Check Express 48h / 7g / 30g
    # /review (alias /opencode) — Code review OpenCode (incrementale, all, status, istruzione libera)
    if cmd in ("/review", "/opencode"):
        return handle_review_command(arg, chat_id, ctx)

    if cmd in ("/checktokens", "/testtokens", "/verifytokens", "/tokencheck"):
        ok, code = _gh_dispatch(owner, repo, "check_oauth_tokens.yml", gh_headers)
        if ok:
            msg = (
                "🔌 <b>Verifica collegamenti YouTube &amp; Gmail avviata!</b>\n"
                "Sto testando i 2 canali YouTube e le 4 caselle Gmail con i Secrets di GitHub Actions "
                "(0 token AI). Riceverai il report tra ~15-20 secondi."
            )
        else:
            msg = f"❌ Errore avvio /checktokens (HTTP {code})."
        tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        return True

    if cmd in ("/ytcomment", "/ytcomments", "/commenti"):
        ok, code = _gh_dispatch(
            owner,
            repo,
            "comments_monitor_cron.yml",
            gh_headers,
            inputs={"notify_if_empty": "true"},
        )
        if ok:
            msg = (
                "💬 <b>Controllo Commenti (YouTube, IG, TikTok) avviato!</b>\n"
                "Sto cercando nuovi commenti per proporre risposte SMM e richieste fan su Telegram."
            )
        else:
            msg = f"❌ Errore avvio /ytcomment (HTTP {code})."
        tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        return True

    if cmd == "/ytcheck":
        ok, code = _gh_dispatch(owner, repo, "yt_launch_express_check.yml", gh_headers)
        if ok:
            msg = (
                "🚨 <b>Check Express YouTube (48h / 7gg / 30gg) avviato!</b>\n"
                f"Sto confrontando i lanci recenti con la mediana di <i>{channels.B()}</i> e <i>{channels.A()}</i>."
            )
        else:
            msg = f"❌ Errore avvio /ytcheck (HTTP {code})."
        tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        return True

    if cmd == "/socialaudit":
        ok, code = _gh_dispatch(owner, repo, "social_audit.yml", gh_headers)
        if ok:
            msg = "📱 <b>Social Audit (Instagram &amp; TikTok) avviato!</b>\nRiceverai le proposte SEO su Telegram con i pulsanti OK/KO."
        else:
            msg = f"❌ Errore avvio /socialaudit (HTTP {code})."
        tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        return True

    # 8) /pulse
    if cmd == "/pulse":
        ok, code = _gh_dispatch(owner, repo, "weekly_pulse.yml", gh_headers)
        if ok:
            msg = "📡 <b>Weekly Creator Pulse avviato!</b>\nRiceverai il riepilogo settimanale completo su Telegram tra pochi secondi."
        else:
            msg = f"❌ Errore avvio /pulse (HTTP {code})."
        tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        return True

    # 8b) /costi (o /ai)
    if cmd in ("/costi", "/ai"):
        from datetime import datetime, timezone
        logs = _gh_read_json(owner, repo, "ai_usage_log.json", gh_headers, [])
        logs = logs if isinstance(logs, list) else []
        if not logs:
            tg_post("sendMessage", {"chat_id": chat_id, "text": "📊 Nessun consumo AI registrato in <code>ai_usage_log.json</code>.", "parse_mode": "HTML"})
            return True

        now_dt = datetime.now(timezone.utc)
        tot_7_eur = tot_30_eur = 0.0
        tok_7 = tok_30 = runs_7 = runs_30 = 0
        by_script: dict[str, float] = {}

        for entry in logs:
            if not isinstance(entry, dict):
                continue
            eur = float(entry.get("cost_eur") or 0.0)
            toks = int(entry.get("total_tokens") or 0)
            sc = str(entry.get("script") or "altro")
            age_d = 999.0
            ts_raw = str(entry.get("timestamp") or "")
            if ts_raw:
                try:
                    dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    age_d = max(0.0, (now_dt - dt).total_seconds() / 86400.0)
                except ValueError:
                    pass
            if age_d <= 30.0:
                tot_30_eur += eur
                tok_30 += toks
                runs_30 += 1
                by_script[sc] = by_script.get(sc, 0.0) + eur
            if age_d <= 7.0:
                tot_7_eur += eur
                tok_7 += toks
                runs_7 += 1

        lines = [
            "📊 <b>Report Consumi &amp; Costi AI (Gemini / Lyria)</b>\n",
            f"• <b>Ultimi 7 giorni:</b> ~<b>€{tot_7_eur:.4f}</b> ({runs_7} run • {tok_7:,} token)",
            f"• <b>Ultimi 30 giorni:</b> ~<b>€{tot_30_eur:.4f}</b> ({runs_30} run • {tok_30:,} token)",
        ]
        if by_script:
            lines.append("\n<b>Top script (30gg):</b>")
            for sc, cost in sorted(by_script.items(), key=lambda x: x[1], reverse=True)[:5]:
                lines.append(f"• <code>{html.escape(sc)}</code>: ~€{cost:.4f}")

        tg_post("sendMessage", {"chat_id": chat_id, "text": "\n".join(lines), "parse_mode": "HTML"})
        return True

    # 9) ok <id> / ko <id>
    if cmd in ("ok", "ko"):
        res_msg = _apply_ok_ko_decision(arg, cmd, owner, repo, gh_headers, ctx)
        tg_post("sendMessage", {"chat_id": chat_id, "text": res_msg, "parse_mode": "HTML"})
        return True


    # Drive Social: audit delle cartelle Drive; con "publish" pubblica le proposte in attesa.
    if cmd in ("/drivesocial", "/socialdrive"):
        wants_publish = arg.strip().lower() in ("publish", "pub", "go")
        workflow_file = "drive_social_publish.yml" if wants_publish else "drive_social_audit.yml"
        ok, code = _gh_dispatch(owner, repo, workflow_file, gh_headers)
        if ok and wants_publish:
            msg = (
                "📣 <b>Pubblicazione Drive avviata!</b>\n"
                "Pubblico le proposte in attesa, dando priorità ai video di traduzione "
                "(TikTok, Instagram Reels, YouTube e YouTube Short)."
            )
        elif ok:
            msg = (
                "📁 <b>Verifica Social da Drive avviata!</b>\n"
                "Sto scansionando <code>suno_viral_agent</code> e <code>Suno_Viral_Agent</code> "
                "per proporre i video pubblicabili su TikTok, Instagram Reels, YouTube e YouTube Shorts."
                "\n\nPer pubblicare le proposte in attesa: <code>/drivesocial publish</code>"
            )
        else:
            msg = f"❌ Errore avvio <code>{workflow_file}</code> (HTTP {code})."
        tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        return True


    return False
