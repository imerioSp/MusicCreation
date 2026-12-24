"""GitHub state / mutation helpers for webhook (split step 4)."""
from api import channels
import base64
import json
import os
import time
import requests

from api.webhook_constants import (
    HISTORY_URL, DISPATCH_URL, TRANSLATE_DISPATCH_URL, SMART_RELEASE_DISPATCH_URL,
    GROK_TRANSLATION_WEBHOOK_URL, GROK_WEBHOOK_KEY,
    PENDING_MAILS_URL, PENDING_UNSUBS_URL, SUBSCRIPTIONS_URL,
)
from api.webhook_utils import (
    gh_get_json_content as _gh_get_json_content_impl,
    is_translation_idea as _is_translation_idea_impl,
    mutate_github_json_with_retry as _mutate_github_json_with_retry_impl,
    resolve_artist_name as _resolve_artist_name_impl,
)


def _wh():
    from api import webhook
    return webhook

def resolve_artist_name(idea):
    return _resolve_artist_name_impl(idea)


def _mutate_history_with_retry(mutator_fn, commit_msg, retries=3):
    """Delega alla helper generica con retry su 409 Conflict."""
    return _wh()._mutate_github_json_with_retry(HISTORY_URL, mutator_fn, commit_msg, retries=retries)


def update_history_and_get_idea(idea_id, new_status):
    def _mut(history):
        for item in history:
            if item.get("id") == idea_id:
                prev_status = item.get("status")
                if prev_status == new_status:
                    return (item, True), False  # already_processed=True
                item["status"] = new_status
                return (item, False), True
        return (None, False), False

    return _wh()._mutate_history_with_retry(_mut, f"Mark idea {idea_id} as {new_status}")


def update_quality_rating(idea_id, rating):
    def _mut(history):
        for item in reversed(history):
            slug_match = idea_id.lower() in str(item.get("title", "")).lower().replace(" ", "_")
            if item.get("id") == idea_id or slug_match:
                if item.get("quality_rating") == rating:
                    return item, False
                item["quality_rating"] = rating
                return item, True
        return None, False

    return _wh()._mutate_history_with_retry(_mut, f"Rate quality {rating} for {idea_id}")


def is_translation_idea(idea):
    return _is_translation_idea_impl(idea)


def trigger_grok_translation(idea):
    if not GROK_TRANSLATION_WEBHOOK_URL:
        return False, "GROK_TRANSLATION_WEBHOOK_URL non configurato su Vercel"

    artist_name = resolve_artist_name(idea)
    payload = {
        "event": "generate_translation",
        "idea_id": str(idea.get("id", "")),
        "title": idea.get("title", ""),
        "artist": artist_name,
        "channel": channels.A(),
        "genre": idea.get("genre", ""),
        "market": idea.get("market", ""),
        "summary": idea.get("summary", ""),
        "prompt": idea.get("prompt", ""),
    }
    headers = {"Content-Type": "application/json"}
    if GROK_WEBHOOK_KEY:
        headers["Authorization"] = f"Bearer {GROK_WEBHOOK_KEY}"

    r = _wh()._http_post(GROK_TRANSLATION_WEBHOOK_URL, json=payload, headers=headers, timeout=15)
    return 200 <= r.status_code < 300, f"HTTP {r.status_code}"


def trigger_autonomous_translation_workflow(idea):
    artist_name = resolve_artist_name(idea)
    payload = {
        "ref": "main",
        "inputs": {
            "title": str(idea.get("title", "")),
            "prompt": str(idea.get("prompt", "")),
            "genre": str(idea.get("genre", "Pop / Dance")),
            "market": str(idea.get("market", "Italian")),
            "summary": str(idea.get("summary", ""))[:1000],
            "artist_name": artist_name,
            "idea_id": str(idea.get("id", "")),
        },
    }
    r = _wh()._http_post(TRANSLATE_DISPATCH_URL, headers=_wh()._gh_headers(), json=payload, timeout=10)
    return r.status_code == 204, artist_name


def trigger_music_workflow(idea):
    artist_name = resolve_artist_name(idea)
    payload = {
        "ref": "main",
        "inputs": {
            "prompt": idea["prompt"],
            "genre": idea["genre"],
            "market": idea["market"],
            "artist_name": artist_name,
            "idea_id": str(idea.get("id", "")),
        },
    }
    r = _wh()._http_post(DISPATCH_URL, headers=_wh()._gh_headers(), json=payload, timeout=10)
    return r.status_code == 204, artist_name



def _mutate_github_json_with_retry(url, mutator_fn, commit_msg, retries=3):
    return _mutate_github_json_with_retry_impl(
        url,
        mutator_fn,
        commit_msg,
        http_get=_wh()._http_get,
        http_put=_wh()._http_put,
        gh_headers=_wh()._gh_headers,
        clear_read_cache=_wh().clear_read_cache,
        retries=retries,
    )


def update_pending_mail(mail_id, new_status):
    def _mut(items):
        for item in items:
            if item.get("id") == mail_id:
                if item.get("status") in ("approved", "sent", "discarded"):
                    return (item, True), False
                item["status"] = new_status
                return (item, False), True
        return (None, False), False

    return _wh()._mutate_github_json_with_retry(PENDING_MAILS_URL, _mut, f"Mark mail {mail_id} as {new_status}")


def update_pending_unsub(unsub_id, new_status):
    def _mut(items):
        for item in items:
            if item.get("id") == unsub_id:
                if item.get("status") in ("approved", "unsubscribed", "manual_link_sent", "kept"):
                    return (item, True), False
                item["status"] = new_status
                return (item, False), True
        return (None, False), False

    return _wh()._mutate_github_json_with_retry(PENDING_UNSUBS_URL, _mut, f"Mark unsubscribe {unsub_id} as {new_status}")


def update_subscription_status(sub_id, new_status):
    def _mut(items):
        for item in items:
            if item.get("id") == sub_id:
                if item.get("status") == new_status and new_status == "cancelled":
                    return (item, True), False
                item["status"] = new_status
                item["updated_at"] = int(time.time())
                return (item, False), True
        return (None, False), False

    return _wh()._mutate_github_json_with_retry(SUBSCRIPTIONS_URL, _mut, f"Update subscription {sub_id} -> {new_status}")


def _normalize_sub_frequency(value):
    f = str(value or "").strip().lower()
    if not f:
        return "monthly"
    if any(k in f for k in ("year", "annu", "anno", "12m")):
        return "yearly"
    if any(k in f for k in ("quarter", "trimestr", "3m")):
        return "quarterly"
    if any(k in f for k in ("week", "settiman")):
        return "weekly"
    if any(k in f for k in ("month", "mensil", "mese", "30d")):
        return "monthly"
    return f


def _subscription_monthly_cost(amount, frequency):
    amt = float(amount or 0.0)
    freq = _normalize_sub_frequency(frequency)
    if freq == "yearly":
        return amt / 12.0
    if freq == "quarterly":
        return amt / 3.0
    if freq == "weekly":
        return amt * 4.33
    if freq == "monthly":
        return amt
    return 0.0


