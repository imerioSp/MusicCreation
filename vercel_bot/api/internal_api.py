"""Internal API for GUI (server-to-server). Fail-closed on INTERNAL_API_SECRET."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import os
import threading
import time
from typing import Any

from flask import Response, jsonify, request


def _wh():
    from api import webhook
    return webhook


class _WH:
    def __getattr__(self, name):
        return getattr(_wh(), name)


wh = _WH()

from api import kv_store
from api.smart_links import build_public_catalog, get_cached_public_catalog
from api.webhook_constants import (
    CURATORS_HISTORY_URL,
    PENDING_MAILS_URL,
    PENDING_REPLIES_URL,
    PENDING_UNSUBS_URL,
    SMART_RELEASE_DISPATCH_URL,
    SOCIAL_APPLY_DISPATCH_URL,
    SOCIAL_PROPOSALS_URL,
    SUBSCRIPTIONS_URL,
    WORKFLOW_RUNS_URL,
    YT_AUDIT_DISPATCH_URL,
    YT_PLAYLIST_APPLY_DISPATCH_URL,
    YT_PLAYLIST_PROPOSALS_URL,
    YT_SCHEDULE_APPLY_DISPATCH_URL,
    YT_SCHEDULE_PROPOSALS_URL,
    YT_APPLY_DISPATCH_URL,
    YT_PROPOSALS_URL,
)
from api.webhook_github_state import (
    _normalize_sub_frequency,
    _subscription_monthly_cost,
    update_history_and_get_idea,
    update_pending_mail,
    update_pending_unsub,
    update_quality_rating,
    update_subscription_status,
)


def _secret() -> str:
    return str(os.environ.get("INTERNAL_API_SECRET") or "").strip()


def _authorized() -> bool:
    secret = _secret()
    if not secret:
        return False
    got = str(request.headers.get("X-Internal-Secret") or "").strip()
    return bool(got) and hmac.compare_digest(got, secret)


def _deny():
    return jsonify({"ok": False, "error": "unauthorized"}), 401


def _ok(data: Any = None, status: int = 200):
    return jsonify({"ok": True, "data": data}), status


def _err(message: str, status: int = 400):
    return jsonify({"ok": False, "error": str(message)[:300]}), status


def _json_body() -> dict:
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def _safe_bool_env(name: str) -> bool:
    return bool(str(os.environ.get(name) or "").strip())


def _load_json(url: str):
    return wh._gh_get_json_content(url)


def _mutate(url: str, mutator, msg: str):
    return wh._mutate_github_json_with_retry(url, mutator, msg)


# --- Idempotenza: claim atomico su KV (Upstash/Vercel) con fallback in-process ---
_IDEM_PREFIX = "mc:idempotency:"
_CLAIMS: dict[str, tuple[float, str]] = {}
_CLAIMS_LOCK = threading.Lock()


def _idem_key(*parts: Any) -> str:
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _request_idem_key(body: dict, *fallback: Any) -> str:
    supplied = str(request.headers.get("Idempotency-Key") or body.get("idempotency_key") or "").strip()
    return _idem_key("client", supplied) if supplied else _idem_key(*fallback)


def _claim(scope: str, key: str, ttl_seconds: int = 900) -> tuple[bool, str]:
    """Acquisisce un claim atomico. Ritorna (acquisito, stato_esistente)."""
    full = f"{_IDEM_PREFIX}{scope}:{key}"
    if kv_store.is_kv_configured():
        acquired = kv_store.kv_set_nx_json(full, {"status": "in_progress", "ts": int(time.time())}, ttl_seconds)
        if acquired is True:
            return True, ""
        if acquired is False:
            existing = kv_store.kv_get_json(full, default={}) or {}
            return False, str(existing.get("status") or "in_progress")
    now = time.time()
    with _CLAIMS_LOCK:
        current = _CLAIMS.get(full)
        if current and current[0] > now:
            return False, current[1]
        _CLAIMS[full] = (now + ttl_seconds, "in_progress")
    return True, ""


def _complete_claim(scope: str, key: str, status: str = "succeeded", ttl_seconds: int = 900) -> None:
    full = f"{_IDEM_PREFIX}{scope}:{key}"
    if kv_store.is_kv_configured():
        kv_store.kv_set_json(full, {"status": status, "ts": int(time.time())}, ex=ttl_seconds)
    with _CLAIMS_LOCK:
        _CLAIMS[full] = (time.time() + ttl_seconds, status)


def _release_claim(scope: str, key: str) -> None:
    full = f"{_IDEM_PREFIX}{scope}:{key}"
    if kv_store.is_kv_configured():
        kv_store.kv_delete(full)
    with _CLAIMS_LOCK:
        _CLAIMS.pop(full, None)


def _get_idea(idea_id: str):
    def _mut(items):
        for item in items:
            if item.get("id") == idea_id:
                return item, False
        return None, False
    return _mutate(wh.HISTORY_URL, _mut, f"Inspect idea {idea_id}")


def _get_proposal(url: str, proposal_id: str):
    def _mut(items):
        for item in items:
            if item.get("id") == proposal_id:
                return item, False
        return None, False
    return _mutate(url, _mut, f"Inspect proposal {proposal_id}")


def internal_health():
    if not _authorized():
        return _deny()
    return _ok({"service": "musiccreation-internal", "status": "ok"})


def internal_dashboard():
    if not _authorized():
        return _deny()

    def _load_history():
        try:
            return _load_json(wh.HISTORY_URL) or []
        except Exception:
            return []

    def _count(url):
        try:
            items = _load_json(url) or []
            return sum(1 for x in items if isinstance(x, dict) and str(x.get("status") or "pending") == "pending")
        except Exception:
            return None

    def _count_runs():
        try:
            r = wh._http_get(WORKFLOW_RUNS_URL, headers=wh._gh_headers(), timeout=10)
            if r.status_code != 200:
                return []
            runs = (r.json() or {}).get("workflow_runs") or []
            out = []
            for run in runs[:8]:
                out.append({
                    "id": run.get("id"),
                    "name": run.get("name"),
                    "status": run.get("status"),
                    "conclusion": run.get("conclusion"),
                    "html_url": run.get("html_url"),
                    "created_at": run.get("created_at"),
                    "updated_at": run.get("updated_at"),
                })
            return out
        except Exception:
            return []

    pending_urls = {
        "mails": PENDING_MAILS_URL,
        "replies": PENDING_REPLIES_URL,
        "unsubs": PENDING_UNSUBS_URL,
        "yt_proposals": YT_PROPOSALS_URL,
        "yt_schedule": YT_SCHEDULE_PROPOSALS_URL,
        "yt_playlist": YT_PLAYLIST_PROPOSALS_URL,
        "social": SOCIAL_PROPOSALS_URL,
    }
    with ThreadPoolExecutor(max_workers=6) as pool:
        fut_history = pool.submit(_load_history)
        fut_runs = pool.submit(_count_runs)
        fut_pending = {k: pool.submit(_count, u) for k, u in pending_urls.items()}
        history = fut_history.result()
        runs = fut_runs.result()
        pending = {k: fut.result() for k, fut in fut_pending.items()}

    recent = []
    for item in list(reversed(history))[:10]:
        if not isinstance(item, dict):
            continue
        recent.append({
            "id": item.get("id"),
            "title": item.get("title"),
            "status": item.get("status"),
            "genre": item.get("genre"),
            "channel": item.get("channel") or item.get("artist"),
            "created_at": item.get("created_at") or item.get("date"),
        })
    tokens = {
        "itphonk": {"configured": _safe_bool_env("YT_REFRESH_TOKEN_ITPHONK")},
        "spim": {"configured": _safe_bool_env("YT_REFRESH_TOKEN_SPIM")},
    }
    return _ok({"pending": pending, "recent": recent, "runs": runs, "tokens": tokens})


def internal_jobs():
    if not _authorized():
        return _deny()
    try:
        r = wh._http_get(WORKFLOW_RUNS_URL, headers=wh._gh_headers(), timeout=10)
        r.raise_for_status()
        runs = (r.json() or {}).get("workflow_runs") or []
        out = []
        for run in runs[:20]:
            out.append({"id": run.get("id"), "name": run.get("name"), "status": run.get("status"), "conclusion": run.get("conclusion"), "html_url": run.get("html_url"), "created_at": run.get("created_at"), "updated_at": run.get("updated_at"), "event": run.get("event")})
        return _ok({"items": out})
    except Exception as e:
        return _err(f"jobs_fetch_failed: {e}", 502)


def internal_music_ideas():
    if not _authorized():
        return _deny()
    try:
        items = _load_json(wh.HISTORY_URL) or []
    except Exception as e:
        return _err(f"history_fetch_failed: {e}", 502)
    status = str(request.args.get("status") or "").strip().lower()
    q = str(request.args.get("q") or "").strip().lower()
    out = []
    for item in reversed(items):
        if not isinstance(item, dict):
            continue
        if status and str(item.get("status") or "").lower() != status:
            continue
        title = str(item.get("title") or "")
        if q and q not in title.lower() and q not in str(item.get("id") or "").lower():
            continue
        out.append({"id": item.get("id"), "title": item.get("title"), "status": item.get("status"), "genre": item.get("genre"), "market": item.get("market"), "channel": item.get("channel") or item.get("artist"), "quality_rating": item.get("quality_rating"), "youtube_url": item.get("youtube_url"), "spotify_url": item.get("spotify_url"), "created_at": item.get("created_at") or item.get("date")})
    limit = min(max(int(request.args.get("limit") or 50), 1), 200)
    return _ok({"items": out[:limit], "total": len(out)})


def internal_music_idea_action(idea_id: str, action: str):
    if not _authorized():
        return _deny()
    action = (action or "").strip().lower()
    body = _json_body()
    try:
        if action == "approve":
            item = _get_idea(idea_id)
            if not item:
                return _err("idea_not_found", 404)
            if item.get("status") == "approved":
                return _ok({"id": idea_id, "status": "approved", "already": True})

            claim_key = _idem_key(idea_id)
            acquired, claim_state = _claim("idea_approve", claim_key, ttl_seconds=900)
            if not acquired:
                # Se l'invio è già partito, completa solo la persistenza dello stato.
                if claim_state == "dispatch_done":
                    saved, already = update_history_and_get_idea(idea_id, "approved")
                    if saved:
                        _complete_claim("idea_approve", claim_key)
                        return _ok({"id": idea_id, "status": "approved", "already": True, "reconciled": True})
                return _ok({"id": idea_id, "status": "approved", "already": True, "pending": True})

            try:
                if wh.is_translation_idea(item):
                    dispatched, _artist = wh.trigger_autonomous_translation_workflow(item)
                else:
                    dispatched, _artist = wh.trigger_music_workflow(item)
            except Exception:
                _release_claim("idea_approve", claim_key)
                raise
            if not dispatched:
                _release_claim("idea_approve", claim_key)
                return _err("dispatch_failed", 502)

            _complete_claim("idea_approve", claim_key, status="dispatch_done")
            saved, already = update_history_and_get_idea(idea_id, "approved")
            if not saved:
                return _err("dispatched_but_state_update_failed", 502)
            _complete_claim("idea_approve", claim_key)
            return _ok({"id": idea_id, "status": "approved", "already": bool(already)})
        if action == "reject":
            item, already = update_history_and_get_idea(idea_id, "rejected")
            if not item:
                return _err("idea_not_found", 404)
            return _ok({"id": idea_id, "status": "rejected", "already": bool(already)})
        if action == "rate":
            rating = str(body.get("rating") or "").strip()
            if not rating:
                return _err("missing_rating", 400)
            item = update_quality_rating(idea_id, rating)
            if not item:
                return _err("idea_not_found", 404)
            return _ok({"id": idea_id, "quality_rating": rating})
        return _err("unknown_action", 400)
    except Exception as e:
        return _err(f"action_failed: {e}", 500)


def internal_music_generate():
    if not _authorized():
        return _deny()
    body = _json_body()
    prompt = str(body.get("prompt") or "").strip()
    if not prompt:
        return _err("missing_prompt", 400)
    idea = {"prompt": prompt, "genre": str(body.get("genre") or "Pop / Dance"), "market": str(body.get("market") or "Italian"), "artist_name": str(body.get("artist_name") or "spim ai project"), "id": str(body.get("idea_id") or "")}
    claim_key = _request_idem_key(body, "music_generate", idea)
    acquired, _state = _claim("music_generate", claim_key, ttl_seconds=900)
    if not acquired:
        return _ok({"dispatched": True, "already": True, "artist_name": idea["artist_name"]})
    ok, artist_name = wh.trigger_music_workflow(idea)
    if not ok:
        _release_claim("music_generate", claim_key)
        return _err("dispatch_failed", 502)
    _complete_claim("music_generate", claim_key)
    return _ok({"dispatched": True, "artist_name": artist_name})


def internal_music_translate():
    if not _authorized():
        return _deny()
    body = _json_body()
    idea = {"title": str(body.get("title") or ""), "prompt": str(body.get("prompt") or ""), "genre": str(body.get("genre") or "Pop / Dance"), "market": str(body.get("market") or "Italian"), "summary": str(body.get("summary") or "")[:1000], "artist_name": str(body.get("artist_name") or "spim ai project"), "id": str(body.get("idea_id") or "")}
    ok, artist_name = wh.trigger_autonomous_translation_workflow(idea)
    if not ok:
        return _err("dispatch_failed", 502)
    return _ok({"dispatched": True, "artist_name": artist_name})


def internal_releases():
    if not _authorized():
        return _deny()
    try:
        items = _load_json(wh.HISTORY_URL) or []
    except Exception as e:
        return _err(f"history_fetch_failed: {e}", 502)
    out = []
    for item in reversed(items):
        if not isinstance(item, dict):
            continue
        if not (item.get("youtube_url") or item.get("spotify_url") or item.get("status") == "released"):
            continue
        out.append({"id": item.get("id"), "title": item.get("title"), "status": item.get("status"), "spotify_url": item.get("spotify_url"), "youtube_url": item.get("youtube_url"), "channel": item.get("channel") or item.get("artist")})
    return _ok({"items": out[:200]})


def internal_release_launch(release_id: str):
    if not _authorized():
        return _deny()
    claim_key = _idem_key("release_launch", release_id)
    acquired, _state = _claim("release_launch", claim_key, ttl_seconds=1800)
    if not acquired:
        return _ok({"dispatched": True, "already": True, "id": release_id})
    try:
        disp = wh._http_post(SMART_RELEASE_DISPATCH_URL, headers=wh._gh_headers(), json={"ref": "main", "inputs": {"target_id": str(release_id)}}, timeout=10)
        if disp.status_code != 204:
            _release_claim("release_launch", claim_key)
            return _err(f"dispatch_failed:{disp.status_code}", 502)
        _complete_claim("release_launch", claim_key, ttl_seconds=1800)
        return _ok({"dispatched": True, "id": release_id})
    except Exception as e:
        _release_claim("release_launch", claim_key)
        return _err(f"dispatch_failed: {e}", 502)


def internal_release_catalog():
    if not _authorized():
        return _deny()
    try:
        tracks = get_cached_public_catalog(lambda: wh._gh_get_json_content(wh.HISTORY_URL))
        return _ok({"items": tracks})
    except Exception as e:
        return _err(f"catalog_failed: {e}", 502)


def _list_proposals(url: str):
    items = _load_json(url) or []
    return [item for item in reversed(items) if isinstance(item, dict)]


def _apply_proposal(url: str, proposal_id: str, action: str, commit_prefix: str, dispatch_url: str | None):
    new_status = "approved" if action == "apply" else "ignored"

    def _mut(items):
        for item in items:
            if item.get("id") == proposal_id:
                if item.get("status") != "pending":
                    return (item, True), False
                item["status"] = new_status
                return (item, False), True
        return (None, False), False

    current = _get_proposal(url, proposal_id)
    if not current:
        return None, False, "not_found"
    if current.get("status") != "pending":
        return current, True, None

    dispatch_claim: str | None = None
    if action == "apply" and dispatch_url:
        dispatch_claim = _idem_key(url, proposal_id, action)
        acquired, claim_state = _claim("proposal_apply", dispatch_claim, ttl_seconds=900)
        if not acquired:
            if claim_state == "dispatch_done":
                try:
                    saved, already = _mutate(url, _mut, f"{commit_prefix} {action} {proposal_id}")
                except Exception as e:
                    return None, False, f"dispatched_but_state_update_failed: {e}"
                if saved:
                    _complete_claim("proposal_apply", dispatch_claim)
                return saved, True, None
            return current, True, None

        try:
            disp = wh._http_post(dispatch_url, headers=wh._gh_headers(), json={"ref":"main","inputs":{"proposal_id": proposal_id}}, timeout=10)
        except Exception:
            _release_claim("proposal_apply", dispatch_claim)
            raise
        if disp.status_code not in (200, 201, 202, 204):
            _release_claim("proposal_apply", dispatch_claim)
            return current, False, f"dispatch_failed:{disp.status_code}"
        _complete_claim("proposal_apply", dispatch_claim, status="dispatch_done")

    try:
        item, already = _mutate(url, _mut, f"{commit_prefix} {action} {proposal_id}")
    except Exception as e:
        if dispatch_claim:
            return None, False, f"dispatched_but_state_update_failed: {e}"
        raise
    if not item:
        return None, False, "not_found"
    if dispatch_claim:
        _complete_claim("proposal_apply", dispatch_claim)
    return item, already, None


def internal_social_proposals():
    if not _authorized():
        return _deny()
    try:
        return _ok({"items": _list_proposals(SOCIAL_PROPOSALS_URL)[:200]})
    except Exception as e:
        return _err(f"fetch_failed: {e}", 502)


def internal_social_proposal_action(proposal_id: str, action: str):
    if not _authorized():
        return _deny()
    if action not in ("apply","ignore"):
        return _err("unknown_action", 400)
    try:
        item, already, err = _apply_proposal(SOCIAL_PROPOSALS_URL, proposal_id, action, "social", SOCIAL_APPLY_DISPATCH_URL)
        if err == "not_found":
            return _err("not_found", 404)
        if err:
            return _err(err, 502)
        return _ok({"id": proposal_id, "status": "approved" if action=="apply" else "ignored", "already": already})
    except Exception as e:
        return _err(f"failed: {e}", 500)


def internal_youtube_proposals(kind: str):
    if not _authorized():
        return _deny()
    mapping = {"schedule": YT_SCHEDULE_PROPOSALS_URL, "playlist": YT_PLAYLIST_PROPOSALS_URL, "audit": YT_PROPOSALS_URL}
    url = mapping.get(kind)
    if not url:
        return _err("unknown_kind", 400)
    try:
        return _ok({"items": _list_proposals(url)[:200]})
    except Exception as e:
        return _err(f"fetch_failed: {e}", 502)


def internal_youtube_proposal_action(kind: str, proposal_id: str, action: str):
    if not _authorized():
        return _deny()
    mapping = {"schedule": (YT_SCHEDULE_PROPOSALS_URL, YT_SCHEDULE_APPLY_DISPATCH_URL, "yt_schedule"), "playlist": (YT_PLAYLIST_PROPOSALS_URL, YT_PLAYLIST_APPLY_DISPATCH_URL, "yt_playlist"), "audit": (YT_PROPOSALS_URL, YT_APPLY_DISPATCH_URL, "yt_audit")}
    conf = mapping.get(kind)
    if not conf:
        return _err("unknown_kind", 400)
    if action not in ("apply","ignore"):
        return _err("unknown_action", 400)
    url, dispatch_url, prefix = conf
    try:
        item, already, err = _apply_proposal(url, proposal_id, action, prefix, dispatch_url)
        if err == "not_found":
            return _err("not_found", 404)
        if err:
            return _err(err, 502)
        return _ok({"id": proposal_id, "status": "approved" if action=="apply" else "ignored", "already": already})
    except Exception as e:
        return _err(f"failed: {e}", 500)


def internal_youtube_audit_run():
    if not _authorized():
        return _deny()
    claim_key = _idem_key("youtube_audit", "global")
    acquired, _state = _claim("youtube_audit", claim_key, ttl_seconds=1800)
    if not acquired:
        return _ok({"dispatched": True, "already": True})
    try:
        disp = wh._http_post(YT_AUDIT_DISPATCH_URL, headers=wh._gh_headers(), json={"ref":"main"}, timeout=10)
        if disp.status_code not in (200,201,202,204):
            _release_claim("youtube_audit", claim_key)
            return _err(f"dispatch_failed:{disp.status_code}", 502)
        _complete_claim("youtube_audit", claim_key, ttl_seconds=1800)
        return _ok({"dispatched": True})
    except Exception as e:
        _release_claim("youtube_audit", claim_key)
        return _err(f"dispatch_failed: {e}", 502)


def internal_tokens_status():
    if not _authorized():
        return _deny()
    return _ok({"channels": {"itphonk": {"configured": _safe_bool_env("YT_REFRESH_TOKEN_ITPHONK")}, "spim": {"configured": _safe_bool_env("YT_REFRESH_TOKEN_SPIM")}}, "oauth": {"clientConfigured": _safe_bool_env("YT_CLIENT_ID") and _safe_bool_env("YT_CLIENT_SECRET"), "stateSecretConfigured": _safe_bool_env("YT_OAUTH_STATE_SECRET")}})


def internal_tokens_refresh_link():
    if not _authorized():
        return _deny()
    body = _json_body()
    channel = str(body.get("channel") or "").strip().lower()
    try:
        from api.webhook_youtube_auth import _get_client_creds, _get_state_secret, build_start_url, is_allowed_channel, sign_state
        from api.webhook_youtube_auth import env_name_for_channel_refresh_token
    except Exception as e:
        return _err(f"module_error:{e}", 500)
    if not is_allowed_channel(channel):
        return _err("invalid_channel", 400)
    secret = _get_state_secret()
    if not secret:
        return _err("missing_state_secret", 500)
    client_id, client_secret = _get_client_creds()
    if not client_id or not client_secret:
        return _err("missing_oauth_client", 500)
    admin_uid = str(os.environ.get("ALLOWED_USER_ID") or "").strip()
    if not admin_uid:
        return _err("missing_allowed_user_id", 500)
    state = sign_state(channel, admin_uid, secret=secret)
    base = str(os.environ.get("PUBLIC_BASE_URL") or "https://music-creation-psi.vercel.app").strip().rstrip("/")
    url = build_start_url(base, channel, state)
    return _ok({"channel": channel, "url": url, "envName": env_name_for_channel_refresh_token(channel), "expiresInSeconds": 600})


def internal_costs_subscriptions():
    if not _authorized():
        return _deny()
    try:
        subs = _load_json(SUBSCRIPTIONS_URL) or []
        out = []
        total_monthly = 0.0
        for s in subs:
            if not isinstance(s, dict):
                continue
            amount = float(s.get("amount_eur") or 0.0)
            freq = _normalize_sub_frequency(s.get("frequency", "monthly"))
            monthly = _subscription_monthly_cost(amount, freq) if amount > 0 else 0.0
            if str(s.get("status")) == "active":
                total_monthly += monthly
            out.append({**s, "frequency": freq, "monthly_eur": round(monthly, 2)})
        return _ok({"items": out, "summary": {"monthly_eur": round(total_monthly,2), "yearly_eur": round(total_monthly*12,2)}})
    except Exception as e:
        return _err(f"fetch_failed: {e}", 502)


def internal_costs_subscription_status(sub_id: str):
    if not _authorized():
        return _deny()
    body = _json_body()
    status = str(body.get("status") or "").strip().lower()
    if status not in ("active","paused","cancelled"):
        return _err("invalid_status", 400)
    item, already = update_subscription_status(sub_id, status)
    if not item:
        return _err("not_found", 404)
    return _ok({"id": sub_id, "status": status, "already": already})


def internal_mail_pending():
    if not _authorized():
        return _deny()
    def _safe(url):
        try:
            items = _load_json(url) or []
            return [x for x in items if isinstance(x, dict)]
        except Exception:
            return []
    return _ok({"mails": _safe(PENDING_MAILS_URL)[:200], "replies": _safe(PENDING_REPLIES_URL)[:200], "unsubs": _safe(PENDING_UNSUBS_URL)[:200]})


def internal_mail_action(kind: str, item_id: str, action: str):
    if not _authorized():
        return _deny()
    if action not in ("approve","discard"):
        return _err("unknown_action", 400)
    try:
        if kind == "mail":
            new_status = "approved" if action == "approve" else "discarded"
            item, already = update_pending_mail(item_id, new_status)
        elif kind == "unsub":
            new_status = "approved" if action == "approve" else "kept"
            item, already = update_pending_unsub(item_id, new_status)
        else:
            return _err("unknown_kind", 400)
        if not item:
            return _err("not_found", 404)
        return _ok({"id": item_id, "status": new_status, "already": already})
    except Exception as e:
        return _err(f"failed: {e}", 500)


def internal_security_status():
    if not _authorized():
        return _deny()
    return _ok({"telegramWebhookSecretConfigured": _safe_bool_env("TELEGRAM_WEBHOOK_SECRET"), "allowedUserConfigured": _safe_bool_env("ALLOWED_USER_ID"), "ytOauthStateSecretConfigured": _safe_bool_env("YT_OAUTH_STATE_SECRET"), "internalApiSecretConfigured": _safe_bool_env("INTERNAL_API_SECRET")})


def internal_curators():
    if not _authorized():
        return _deny()
    try:
        items = _load_json(CURATORS_HISTORY_URL) or []
        return _ok({"items": [x for x in reversed(items) if isinstance(x, dict)][:200]})
    except Exception as e:
        return _err(f"fetch_failed: {e}", 502)


def register_internal_routes(app):
    app.add_url_rule("/api/internal/health", "internal_health", internal_health, methods=["GET"])
    app.add_url_rule("/api/internal/dashboard", "internal_dashboard", internal_dashboard, methods=["GET"])
    app.add_url_rule("/api/internal/jobs", "internal_jobs", internal_jobs, methods=["GET"])
    app.add_url_rule("/api/internal/music/ideas", "internal_music_ideas", internal_music_ideas, methods=["GET"])
    app.add_url_rule("/api/internal/releases", "internal_releases", internal_releases, methods=["GET"])
    app.add_url_rule("/api/internal/releases/catalog", "internal_release_catalog", internal_release_catalog, methods=["GET"])
    app.add_url_rule("/api/internal/social/proposals", "internal_social_proposals", internal_social_proposals, methods=["GET"])
    app.add_url_rule("/api/internal/youtube/proposals/<kind>", "internal_youtube_proposals", internal_youtube_proposals, methods=["GET"])
    app.add_url_rule("/api/internal/tokens/status", "internal_tokens_status", internal_tokens_status, methods=["GET"])
    app.add_url_rule("/api/internal/costs/subscriptions", "internal_costs_subscriptions", internal_costs_subscriptions, methods=["GET"])
    app.add_url_rule("/api/internal/mail/pending", "internal_mail_pending", internal_mail_pending, methods=["GET"])
    app.add_url_rule("/api/internal/security/status", "internal_security_status", internal_security_status, methods=["GET"])
    app.add_url_rule("/api/internal/curators", "internal_curators", internal_curators, methods=["GET"])
    app.add_url_rule("/api/internal/music/ideas/<idea_id>/<action>", "internal_music_idea_action", internal_music_idea_action, methods=["POST"])
    app.add_url_rule("/api/internal/music/generate", "internal_music_generate", internal_music_generate, methods=["POST"])
    app.add_url_rule("/api/internal/music/translate", "internal_music_translate", internal_music_translate, methods=["POST"])
    app.add_url_rule("/api/internal/releases/<release_id>/launch", "internal_release_launch", internal_release_launch, methods=["POST"])
    app.add_url_rule("/api/internal/social/proposals/<proposal_id>/<action>", "internal_social_proposal_action", internal_social_proposal_action, methods=["POST"])
    app.add_url_rule("/api/internal/youtube/proposals/<kind>/<proposal_id>/<action>", "internal_youtube_proposal_action", internal_youtube_proposal_action, methods=["POST"])
    app.add_url_rule("/api/internal/youtube/audit/run", "internal_youtube_audit_run", internal_youtube_audit_run, methods=["POST"])
    app.add_url_rule("/api/internal/tokens/refresh-link", "internal_tokens_refresh_link", internal_tokens_refresh_link, methods=["POST"])
    app.add_url_rule("/api/internal/costs/subscriptions/<sub_id>/status", "internal_costs_subscription_status", internal_costs_subscription_status, methods=["POST"])
    app.add_url_rule("/api/internal/mail/<kind>/<item_id>/<action>", "internal_mail_action", internal_mail_action, methods=["POST"])
