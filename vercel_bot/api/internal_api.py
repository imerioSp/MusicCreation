"""Internal API for GUI (server-to-server). Fail-closed on INTERNAL_API_SECRET."""
from __future__ import annotations

import re
from api import channels
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import base64
import hashlib
import hmac
import json
import os
import threading
import time
import uuid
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
    COMMENTS_MONITOR_DISPATCH_URL,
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


def redact(value: object) -> str:
    """Toglie email e URL dai dettagli scritti nel log server."""
    text = re.sub(r"(?i)https?://\S+", "<url>", str(value))
    return re.sub(r"[\w.+-]+@[\w.-]+", "<email>", text)


_ERROR_CODE_RE = re.compile(r"[a-z_]+")
# Azioni che inviano o pubblicano: senza un claim atomico condiviso non partono.
_FAIL_CLOSED_SCOPES = frozenset({"proposal_apply", "proposal_retry", "release_launch", "comment_approve"})


class IdempotencyUnavailable(RuntimeError):
    """Il KV necessario a evitare invii o pubblicazioni doppie non è disponibile."""


def _ok(data: Any = None, status: int = 200):
    return jsonify({"ok": True, "data": data}), status


def _err(message: str, status: int = 400):
    """Al client arriva solo il codice; il dettaglio dell'eccezione resta nel log server."""
    code, sep, detail = str(message).partition(":")
    if sep and _ERROR_CODE_RE.fullmatch(code) and (code.endswith("failed") or code == "module_error"):
        print(f"[internal_api] {code}: {redact(detail.strip())[:300]}")
        message = code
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
    local_allowed = str(os.environ.get("IDEMPOTENCY_ALLOW_LOCAL") or "").strip() == "1"
    if scope in _FAIL_CLOSED_SCOPES and (kv_store.is_kv_configured() or not local_allowed):
        raise IdempotencyUnavailable(scope)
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


# Stati ammessi per le azioni di recupero (allineati alla matrice della GUI).
_RETRY_STATES = {"error", "failed", "partial", "applied_with_errors"}
_REAPPROVE_STATES = {"ignored", "rejected", "discarded", "error", "failed", "partial", "applied_with_errors"}
_AUDIT_LOG_MAX = 25
_PREVIOUS_ATTEMPTS_MAX = 10
_RETRY_CLAIM_TTL = 900


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_platforms(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for raw in value:
        plat = str(raw or "").strip().lower()
        if plat and plat not in out:
            out.append(plat)
    return out


def _item_platforms(item: dict) -> list[str]:
    eligible = _normalize_platforms(item.get("eligible_platforms"))
    if eligible:
        return eligible
    single = str(item.get("platform") or "").strip().lower()
    if single:
        return [single]
    for field in ("last_outcomes", "platform_attempts"):
        data = item.get(field)
        if isinstance(data, dict) and data:
            return [str(k).lower() for k in data]
    return []


def _outcome_ok(value: Any) -> bool:
    return str(value or "").strip().upper().startswith("OK")


def _platform_view(item: dict) -> dict:
    """Aggiunge al volo i campi letti dalla GUI senza scrivere sul repository."""
    view = dict(item)
    platforms = _item_platforms(item)
    if platforms and not view.get("eligible_platforms"):
        view["eligible_platforms"] = platforms
    outcomes = view.get("last_outcomes") if isinstance(view.get("last_outcomes"), dict) else {}
    attempts = view.get("platform_attempts") if isinstance(view.get("platform_attempts"), dict) else {}
    merged = {str(k): str(v) for k, v in outcomes.items()}
    for plat, attempt in attempts.items():
        if not isinstance(attempt, dict):
            continue
        state = str(attempt.get("state") or "")
        if _outcome_ok(merged.get(plat)):
            continue
        if state == "ok":
            merged[str(plat)] = "OK " + str(attempt.get("detail") or "")
        elif state == "error":
            merged[str(plat)] = "errore: " + str(attempt.get("detail") or "invio fallito")
        elif state == "dispatching":
            merged[str(plat)] = "in corso: nuovo tentativo"
    if merged:
        view["last_outcomes"] = merged
    return view


def _append_audit(
    item: dict,
    action: str,
    *,
    from_status: str = "",
    to_status: str = "",
    platforms: list[str] | None = None,
    request_id: str = "",
    detail: str = "",
) -> None:
    log = item.get("audit_log")
    if not isinstance(log, list):
        log = []
    log.append({
        "at": _now_iso(),
        "action": action,
        "from": from_status,
        "to": to_status,
        "platforms": list(platforms or []),
        "request_id": request_id,
        "detail": str(detail)[:200],
        "source": "internal_api",
    })
    item["audit_log"] = log[-_AUDIT_LOG_MAX:]


def _request_id(body: dict) -> str:
    return str(request.headers.get("X-Request-Id") or body.get("request_id") or "").strip()[:80]


# --- Paginazione cursor e filtri comuni per liste/archivio ---
_DEFAULT_PAGE_SIZE = 50
_MAX_PAGE_SIZE = 200


def _encode_cursor(offset: int) -> str:
    raw = f"o:{max(int(offset), 0)}".encode("ascii")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(value: str) -> int:
    raw = str(value or "").strip()
    if not raw:
        return 0
    try:
        padded = raw + "=" * (-len(raw) % 4)
        text = base64.urlsafe_b64decode(padded.encode("ascii")).decode("ascii")
        if text.startswith("o:"):
            return max(int(text[2:]), 0)
    except Exception:
        return 0
    return 0


def _arg_int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(request.args.get(name) or default)
    except (TypeError, ValueError):
        value = default
    return min(max(value, low), high)


def _paginate(items: list, *, page_size: int | None = None) -> tuple[list, dict]:
    """Taglia una lista già filtrata/ordinata e restituisce metadati cursor.

    Il cursor è opaco per la GUI e indica l'offset nella lista filtrata: il
    vecchio parametro veniva accettato ma ignorato, restituendo sempre la testa.
    """
    limit = _arg_int("limit", page_size or _DEFAULT_PAGE_SIZE, 1, _MAX_PAGE_SIZE)
    offset = _decode_cursor(request.args.get("cursor"))
    total = len(items)
    page = items[offset:offset + limit]
    next_offset = offset + len(page)
    next_cursor = _encode_cursor(next_offset) if next_offset < total else ""
    return page, {
        "total": total,
        "limit": limit,
        "next_cursor": next_cursor,
        "has_more": bool(next_cursor),
    }


def _csv_arg(name: str) -> list[str]:
    return [
        part.strip().lower()
        for part in str(request.args.get(name) or "").split(",")
        if part.strip()
    ]


def _text_match(item: dict, needle: str, fields: tuple[str, ...]) -> bool:
    if not needle:
        return True
    low = needle.lower()
    return any(low in str(item.get(field) or "").lower() for field in fields)


def _parse_when(value: Any) -> datetime | None:
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (ValueError, OSError, OverflowError):
            return None
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.combine(date.fromisoformat(text), datetime.min.time())
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


_ITEM_TIME_FIELDS = (
    "timestamp", "created_at", "date", "updated_at", "applied_at",
    "reapproved_at", "retry_requested_at", "published_at", "sent_at",
)


def _item_when(item: dict) -> datetime | None:
    for field in _ITEM_TIME_FIELDS:
        when = _parse_when(item.get(field))
        if when:
            return when
    return None


def _period_bounds() -> tuple[datetime | None, datetime | None]:
    """Legge ?from=&to= (ISO o epoch). `to` alla data inclusa fino a 23:59:59."""
    start = _parse_when(request.args.get("from"))
    end_raw = str(request.args.get("to") or "").strip()
    end = _parse_when(end_raw)
    if end and len(end_raw) == 10:
        end = end.replace(hour=23, minute=59, second=59, microsecond=999999)
    return start, end


def _in_period(item: dict, start: datetime | None, end: datetime | None) -> bool:
    if not start and not end:
        return True
    when = _item_when(item)
    if not when:
        return False
    if start and when < start:
        return False
    if end and when > end:
        return False
    return True


def _filter_items(
    items: list[dict],
    *,
    text_fields: tuple[str, ...],
    platform_field: str | None = "platform",
    channel_field: str | None = "channel",
    category_field: str | None = "category",
    default_status: str | None = None,
) -> list[dict]:
    statuses = _csv_arg("status")
    platforms = _csv_arg("platform")
    channels = _csv_arg("channel")
    categories = _csv_arg("category")
    needle = str(request.args.get("q") or "").strip()
    start, end = _period_bounds()
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or default_status or "").strip().lower()
        if statuses and status not in statuses:
            continue
        if platforms and platform_field and str(item.get(platform_field) or "").strip().lower() not in platforms:
            continue
        if channels and channel_field and str(item.get(channel_field) or "").strip().lower() not in channels:
            continue
        if categories and category_field and str(item.get(category_field) or "").strip().lower() not in categories:
            continue
        if not _text_match(item, needle, text_fields):
            continue
        if not _in_period(item, start, end):
            continue
        out.append(item)
    return out


def _apply_mode_for_platforms(platforms: list[str]) -> str:
    def _is_thumb(p: str) -> bool:
        return any(k in p for k in ("thumb", "cover", "copertina"))

    def _is_meta(p: str) -> bool:
        return any(k in p for k in ("meta", "seo", "config", "descri", "title", "tag"))

    if platforms and all(_is_thumb(p) for p in platforms):
        return "thumb"
    if platforms and all(_is_meta(p) for p in platforms):
        return "meta"
    return "all"


def _dispatch_inputs(commit_prefix: str, proposal_id: str, platforms: list[str] | None = None) -> dict:
    if commit_prefix == "yt_audit":
        return {"target_id": proposal_id, "apply_mode": _apply_mode_for_platforms(list(platforms or []))}
    inputs: dict[str, Any] = {"proposal_id": proposal_id}
    # Il workflow di apply riceve solo le piattaforme selezionate (retry delle
    # mancanti): se il campo manca, il workflow mantiene il comportamento pieno.
    if platforms:
        inputs["platforms"] = ",".join(platforms)
    return inputs


def _archive_active_attempts(item: dict, from_status: str, note: str = "") -> None:
    """D-13: al rimando gli esiti della pubblicazione precedente diventano storico.

    ``last_outcomes``/``platform_attempts`` vengono spostati in
    ``previous_attempts`` e azzerati: il retry successivo deve ragionare solo
    sull'esecuzione corrente, non saltare piattaforme per esiti vecchi.
    """
    outcomes = item.get("last_outcomes") if isinstance(item.get("last_outcomes"), dict) else {}
    attempts = item.get("platform_attempts") if isinstance(item.get("platform_attempts"), dict) else {}
    if outcomes or attempts:
        history = item.get("previous_attempts") if isinstance(item.get("previous_attempts"), list) else []
        history = [entry for entry in history if isinstance(entry, dict)]
        history.append({
            "at": _now_iso(),
            "from_status": from_status,
            "note": note,
            "last_outcomes": dict(outcomes),
            "platform_attempts": {
                key: dict(value) if isinstance(value, dict) else value
                for key, value in attempts.items()
            },
        })
        item["previous_attempts"] = history[-_PREVIOUS_ATTEMPTS_MAX:]
    item["last_outcomes"] = {}
    item["platform_attempts"] = {}


def _reapprove_proposal(url: str, proposal_id: str, commit_prefix: str, body: dict):
    current = _get_proposal(url, proposal_id)
    if not current:
        return None, False, "not_found", ""
    from_status = str(current.get("status") or "pending").strip().lower()
    if from_status == "pending":
        return current, True, None, from_status
    if from_status not in _REAPPROVE_STATES:
        return current, False, f"invalid_state:{from_status}", from_status
    req_id = _request_id(body)
    note = str(body.get("note") or "").strip()[:500]

    def _mut(items):
        for item in items:
            if item.get("id") != proposal_id:
                continue
            cur = str(item.get("status") or "pending").strip().lower()
            if cur == "pending":
                return (item, True), False
            if cur not in _REAPPROVE_STATES:
                return (item, False), False
            _archive_active_attempts(item, cur, note)
            item["status"] = "pending"
            item["reapproved_at"] = _now_iso()
            item["reapproved_note"] = note
            _append_audit(item, "reapprove", from_status=cur, to_status="pending", request_id=req_id, detail=note)
            return (item, False), True
        return (None, False), False

    item, already = _mutate(url, _mut, f"{commit_prefix} reapprove {proposal_id}")
    if not item:
        return None, False, "not_found", from_status
    if not already and str(item.get("status") or "").strip().lower() != "pending":
        return item, False, f"invalid_state:{item.get('status')}", from_status
    return item, already, None, from_status


_REPUBLISH_STATES = {"applied", "sent"}
_REPUBLISH_STRIP = {
    "id",
    "status",
    "created_at",
    "updated_at",
    "approved_at",
    "applied_at",
    "sent_at",
    "published_at",
    "retry_requested_at",
    "reapproved_at",
    "reapproved_note",
    "republished_to",
    "republished_from",
    "republished_at",
    "last_outcomes",
    "platform_attempts",
    "previous_attempts",
    "audit_log",
    "error",
}


def _republish_proposal(url: str, proposal_id: str, commit_prefix: str, body: dict):
    """Duplica una proposta già pubblicata in una nuova `pending`.

    Non è un rimando: l'originale resta pubblicata e intoccata (sola lettura).
    La conferma esplicita (`confirm: true`) è obbligatoria e il doppio invio è
    idempotente grazie al legame `republished_to` sull'originale.
    """
    if body.get("confirm") is not True:
        return None, False, "confirmation_required", ""
    current = _get_proposal(url, proposal_id)
    if not current:
        return None, False, "not_found", ""
    from_status = str(current.get("status") or "").strip().lower()
    if from_status not in _REPUBLISH_STATES:
        return current, False, f"invalid_state:{from_status}", from_status

    def _mut(items):
        for item in items:
            if item.get("id") != proposal_id:
                continue
            cur = str(item.get("status") or "").strip().lower()
            if cur not in _REPUBLISH_STATES:
                return (item, False), False
            existing_id = str(item.get("republished_to") or "")
            if existing_id:
                for other in items:
                    if other.get("id") == existing_id:
                        return (other, True), False
            suffix = uuid.uuid4().hex[:8]
            duplicate = {key: value for key, value in item.items() if key not in _REPUBLISH_STRIP}
            duplicate.update({
                "id": f"{proposal_id}-r{suffix}",
                "status": "pending",
                "created_at": _now_iso(),
                "updated_at": _now_iso(),
                "republished_from": proposal_id,
            })
            if item.get("dedup_key"):
                duplicate["dedup_key"] = f"{item['dedup_key']}-r{suffix}"
            items.append(duplicate)
            item["republished_to"] = duplicate["id"]
            item["republished_at"] = _now_iso()
            _append_audit(
                item,
                "republish",
                from_status=cur,
                to_status="pending",
                detail=f"duplicato {duplicate['id']}",
            )
            return (duplicate, False), True
        return (None, False), False

    item, already = _mutate(url, _mut, f"{commit_prefix} republish {proposal_id}")
    if not item:
        return None, False, "not_found", from_status
    return item, already, None, from_status


# "republish" entra qui quando l'endpoint Ripubblica (PR #211) sarà su main:
# oggi la funzione singola non esiste ancora su questo branch.
_BULK_ACTIONS = ("apply", "ignore", "reapprove")
_BULK_MAX = 20


def _bulk_proposal_action(
    url: str,
    ids: list[Any],
    action: str,
    prefix: str,
    dispatch_url: str | None,
    body: dict,
    blocked_apply_actions: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """Esegue un'azione su più proposte, una alla volta.

    Ogni item riusa la funzione singola, quindi eredita la sua idempotenza
    (claim di dispatch compreso): un doppio invio non invia due volte.
    Un errore su un item non ferma gli altri. `blocked_apply_actions` esclude
    dal solo apply le proposte con quell'azione (es. delete, che richiede la
    doppia conferma dedicata).
    """
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in ids:
        proposal_id = str(raw or "").strip()
        if not proposal_id or proposal_id in seen:
            continue
        seen.add(proposal_id)
        try:
            if action in ("apply", "ignore"):
                item, already, err = _apply_proposal(
                    url,
                    proposal_id,
                    action,
                    prefix,
                    dispatch_url,
                    blocked_apply_actions=blocked_apply_actions,
                )
            elif action == "reapprove":
                item, already, err, _from = _reapprove_proposal(url, proposal_id, prefix, body)
            else:
                # Difesa in profondità: _bulk_request valida già l'azione, ma
                # un'azione futura aggiunta a _BULK_ACTIONS senza handler non
                # deve finire per errore nel ramo reapprove (fail-open).
                results.append({
                    "id": proposal_id,
                    "ok": False,
                    "already": False,
                    "status": None,
                    "error": "unsupported_action",
                })
                continue
            results.append({
                "id": proposal_id,
                "ok": err is None,
                "already": bool(already),
                "status": (item or {}).get("status"),
                "error": err,
            })
        except Exception as exc:
            results.append({
                "id": proposal_id,
                "ok": False,
                "already": False,
                "status": None,
                "error": "failed",
            })
    return results


def _bulk_request(body: dict):
    """Valida il body di un bulk. Ritorna (action, ids, errore)."""
    if body.get("confirm") is not True:
        return "", [], "confirmation_required"
    action = str(body.get("action") or "").strip().lower()
    if action not in _BULK_ACTIONS:
        return action, [], "unknown_action"
    raw_ids = body.get("ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        return action, [], "missing_ids"
    ids = [str(item or "").strip() for item in raw_ids if str(item or "").strip()]
    if not ids:
        return action, [], "missing_ids"
    if len(set(ids)) > _BULK_MAX:
        return action, ids, f"too_many_ids:{_BULK_MAX}"
    return action, ids, None


def _restore_retry_state(
    url: str,
    proposal_id: str,
    platforms: list[str],
    commit_prefix: str,
    reason: str = "invio non riuscito",
) -> bool:
    """Riporta a `error` le piattaforme rimaste in `dispatching` dopo un dispatch fallito.

    Ritorna True se lo stato è stato ripristinato (o non c'era nulla da ripristinare),
    False se la scrittura sul repository è fallita: in quel caso il chiamante non deve
    promettere un retry immediato, perché la piattaforma risulterebbe ancora in corso.
    """
    def _mut(items):
        for item in items:
            if item.get("id") != proposal_id:
                continue
            attempts = item.get("platform_attempts") if isinstance(item.get("platform_attempts"), dict) else {}
            outcomes = item.get("last_outcomes") if isinstance(item.get("last_outcomes"), dict) else {}
            touched = []
            for plat in platforms:
                prev = attempts.get(plat) if isinstance(attempts.get(plat), dict) else {}
                if str(prev.get("state") or "") != "dispatching":
                    continue
                detail = str(reason or prev.get("detail") or "invio non riuscito")[:200]
                attempts[plat] = {"state": "error", "at": _now_iso(), "detail": detail, "request_id": prev.get("request_id", "")}
                outcomes[plat] = f"errore: {detail}"
                touched.append(plat)
            item["platform_attempts"] = attempts
            item["last_outcomes"] = outcomes
            if touched:
                _append_audit(
                    item,
                    "retry_failed",
                    from_status=str(item.get("status") or ""),
                    to_status=str(item.get("status") or ""),
                    platforms=touched,
                    detail=str(reason or "")[:200],
                )
            return (item, False), bool(touched)
        return (None, False), False

    try:
        _mutate(url, _mut, f"{commit_prefix} retry-failed {proposal_id}")
    except Exception as exc:
        print(f"[retry] ripristino stato fallito per {proposal_id}: {exc}")
        return False
    return True


def _retry_proposal(
    url: str,
    proposal_id: str,
    commit_prefix: str,
    dispatch_url: str,
    body: dict,
):
    current = _get_proposal(url, proposal_id)
    if not current:
        return None, False, "not_found", [], []
    status = str(current.get("status") or "").strip().lower()
    if status not in _RETRY_STATES:
        return current, False, f"invalid_state:{status}", [], []

    platforms = _item_platforms(current)
    requested = _normalize_platforms(body.get("platforms"))
    if not platforms:
        # Proposta senza dettaglio per piattaforma: un retry generico è comunque utile.
        platforms = requested or ["all"]
    outcomes = current.get("last_outcomes") if isinstance(current.get("last_outcomes"), dict) else {}
    attempts = current.get("platform_attempts") if isinstance(current.get("platform_attempts"), dict) else {}
    if requested:
        unknown = [p for p in requested if p not in platforms]
        if unknown:
            return current, False, "invalid_platforms:" + ",".join(unknown), [], []
        selected = requested
    else:
        selected = platforms

    already_ok = [
        p for p in selected
        if _outcome_ok(outcomes.get(p)) or str((attempts.get(p) or {}).get("state") or "") == "ok"
    ]

    def _in_flight(plat: str) -> bool:
        attempt = attempts.get(plat) if isinstance(attempts.get(plat), dict) else {}
        if str(attempt.get("state") or "") != "dispatching":
            return False
        try:
            started = datetime.fromisoformat(str(attempt.get("at") or ""))
        except Exception:
            return False
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - started).total_seconds() < _RETRY_CLAIM_TTL

    in_flight = [p for p in selected if _in_flight(p)]
    skipped = already_ok + [p for p in in_flight if p not in already_ok]
    candidates = [p for p in selected if p not in skipped]
    if not candidates:
        # Un invio è già in corso: no-op idempotente, nessun nuovo job.
        if in_flight:
            return current, True, None, [], skipped
        # Niente da inviare (tutte già riuscite): messaggio esplicito, stato invariato.
        return current, True, "no_candidates", [], skipped

    claim_key = _idem_key(url, proposal_id, tuple(candidates))
    acquired, _claim_state = _claim("proposal_retry", claim_key, ttl_seconds=_RETRY_CLAIM_TTL)
    if not acquired:
        return current, True, None, candidates, skipped
    req_id = _request_id(body)

    def _mark(items):
        for item in items:
            if item.get("id") != proposal_id:
                continue
            att = item.get("platform_attempts") if isinstance(item.get("platform_attempts"), dict) else {}
            out = item.get("last_outcomes") if isinstance(item.get("last_outcomes"), dict) else {}
            for plat in candidates:
                prev = att.get(plat) if isinstance(att.get(plat), dict) else {}
                detail = str(prev.get("detail") or out.get(plat) or "nessun esito precedente")[:200]
                att[plat] = {"state": "dispatching", "at": _now_iso(), "detail": detail, "request_id": req_id}
                out[plat] = "in corso: nuovo tentativo"
            item["platform_attempts"] = att
            item["last_outcomes"] = out
            item["retry_requested_at"] = _now_iso()
            _append_audit(item, "retry", from_status=status, to_status=str(item.get("status") or status), platforms=candidates, request_id=req_id)
            return (item, False), True
        return (None, False), False

    try:
        marked, _ = _mutate(url, _mark, f"{commit_prefix} retry {proposal_id}")
    except Exception:
        _release_claim("proposal_retry", claim_key)
        raise
    if not marked:
        _release_claim("proposal_retry", claim_key)
        return None, False, "not_found", candidates, skipped

    inputs = _dispatch_inputs(commit_prefix, proposal_id, candidates)
    try:
        disp = wh._http_post(dispatch_url, headers=wh._gh_headers(), json={"ref": "main", "inputs": inputs}, timeout=10)
    except Exception:
        _restore_retry_state(
            url, proposal_id, candidates, commit_prefix, "invio non riuscito: errore di rete"
        )
        _release_claim("proposal_retry", claim_key)
        raise
    if disp.status_code not in (200, 201, 202, 204):
        restored = _restore_retry_state(
            url,
            proposal_id,
            candidates,
            commit_prefix,
            f"invio non riuscito (HTTP {disp.status_code})",
        )
        _release_claim("proposal_retry", claim_key)
        if not restored:
            # Stato non ripristinato: non prometto un retry immediato (risulterebbe in corso).
            return current, False, f"dispatch_failed_state_pending:{disp.status_code}", candidates, skipped
        return current, False, f"dispatch_failed:{disp.status_code}", candidates, skipped
    _complete_claim("proposal_retry", claim_key)
    return marked, False, None, candidates, skipped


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
        "channel_b": {"configured": _safe_bool_env(channels.env_name("YT_REFRESH_TOKEN", "channel_b"))},
        "channel_a": {"configured": _safe_bool_env(channels.env_name("YT_REFRESH_TOKEN", "channel_a"))},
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
    filtered = _filter_items(
        [item for item in reversed(items) if isinstance(item, dict)],
        text_fields=("title", "id", "channel", "artist", "genre", "market"),
    )
    page, meta = _paginate([
        {"id": item.get("id"), "title": item.get("title"), "status": item.get("status"), "genre": item.get("genre"), "market": item.get("market"), "channel": item.get("channel") or item.get("artist"), "quality_rating": item.get("quality_rating"), "youtube_url": item.get("youtube_url"), "spotify_url": item.get("spotify_url"), "created_at": item.get("created_at") or item.get("date")}
        for item in filtered
    ])
    return _ok({"items": page, **meta})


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
    idea = {"prompt": prompt, "genre": str(body.get("genre") or "Pop / Dance"), "market": str(body.get("market") or "Italian"), "artist_name": str(body.get("artist_name") or channels.A()), "id": str(body.get("idea_id") or "")}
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
    idea = {"title": str(body.get("title") or ""), "prompt": str(body.get("prompt") or ""), "genre": str(body.get("genre") or "Pop / Dance"), "market": str(body.get("market") or "Italian"), "summary": str(body.get("summary") or "")[:1000], "artist_name": str(body.get("artist_name") or channels.A()), "id": str(body.get("idea_id") or "")}
    claim_key = _request_idem_key(body, "music_translate", idea)
    acquired, _state = _claim("music_translate", claim_key, ttl_seconds=900)
    if not acquired:
        return _ok({"dispatched": True, "already": True, "artist_name": idea["artist_name"]})
    ok, artist_name = wh.trigger_autonomous_translation_workflow(idea)
    if not ok:
        _release_claim("music_translate", claim_key)
        return _err("dispatch_failed", 502)
    _complete_claim("music_translate", claim_key)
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
        out.append({"id": item.get("id"), "title": item.get("title"), "status": item.get("status"), "spotify_url": item.get("spotify_url"), "youtube_url": item.get("youtube_url"), "channel": item.get("channel") or item.get("artist"), "release_status": item.get("release_status"), "release_platforms": item.get("release_platforms") or {}, "release_updated_at": item.get("release_updated_at")})
    filtered = _filter_items(out, text_fields=("title", "id", "channel", "artist"), platform_field=None, category_field=None)
    # Default legacy: prima della paginazione l'endpoint restituiva fino a 200.
    page, meta = _paginate(filtered, page_size=_MAX_PAGE_SIZE)
    return _ok({"items": page, **meta})


def internal_release_launch(release_id: str):
    if not _authorized():
        return _deny()
    claim_key = _idem_key("release_launch", release_id)
    # 10 minuti = timeout del workflow: oltre, la release è comunque finita e un
    # retry (es. release parziale) deve poter ripartire.
    acquired, _state = _claim("release_launch", claim_key, ttl_seconds=600)
    if not acquired:
        return _ok({"dispatched": True, "already": True, "id": release_id})
    try:
        disp = wh._http_post(SMART_RELEASE_DISPATCH_URL, headers=wh._gh_headers(), json={"ref": "main", "inputs": {"target_id": str(release_id)}}, timeout=10)
        if disp.status_code != 204:
            _release_claim("release_launch", claim_key)
            return _err(f"dispatch_failed:{disp.status_code}", 502)
        _complete_claim("release_launch", claim_key, ttl_seconds=600)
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


def _apply_proposal(
    url: str,
    proposal_id: str,
    action: str,
    commit_prefix: str,
    dispatch_url: str | None,
    blocked_apply_actions: tuple[str, ...] = (),
):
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
    current_action = str(current.get("action") or "").strip().lower()
    if action == "apply" and current_action in blocked_apply_actions:
        # Es. delete: l'eliminazione passa solo dal flusso a doppia conferma,
        # mai da un bulk.
        return current, False, f"requires_single_confirm:{current_action}"

    dispatch_claim: str | None = None
    if action == "apply" and dispatch_url:
        dispatch_claim = _idem_key(url, proposal_id, action)
        acquired, claim_state = _claim("proposal_apply", dispatch_claim, ttl_seconds=900)
        if not acquired:
            if claim_state == "dispatch_done":
                try:
                    saved, already = _mutate(url, _mut, f"{commit_prefix} {action} {proposal_id}")
                except Exception as e:
                    return None, False, "dispatched_but_state_update_failed"
                if saved:
                    _complete_claim("proposal_apply", dispatch_claim)
                return saved, True, None
            return current, True, None

        try:
            disp = wh._http_post(dispatch_url, headers=wh._gh_headers(), json={"ref": "main", "inputs": _dispatch_inputs(commit_prefix, proposal_id)}, timeout=10)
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
            return None, False, "dispatched_but_state_update_failed"
        raise
    if not item:
        return None, False, "not_found"
    if dispatch_claim:
        _complete_claim("proposal_apply", dispatch_claim)
    return item, already, None


def internal_social_proposals_bulk():
    if not _authorized():
        return _deny()
    body = _json_body()
    action, ids, err = _bulk_request(body)
    if err:
        return _err(err, 400)
    results = _bulk_proposal_action(
        SOCIAL_PROPOSALS_URL, ids, action, "social", SOCIAL_APPLY_DISPATCH_URL, body
    )
    return _ok({"action": action, "requested": len(set(ids)), "results": results})


def internal_social_proposals():
    if not _authorized():
        return _deny()
    try:
        items = _filter_items(
            _list_proposals(SOCIAL_PROPOSALS_URL),
            text_fields=("title", "id", "channel", "artist", "platform", "category"),
            default_status="pending",
        )
        page, meta = _paginate([_platform_view(item) for item in items], page_size=_MAX_PAGE_SIZE)
        return _ok({"items": page, **meta})
    except Exception as e:
        return _err(f"fetch_failed: {e}", 502)


def _action_error_response(err: str):
    if err == "not_found":
        return _err("not_found", 404)
    if err == "no_candidates":
        return _err(err, 409)
    if err.startswith("invalid_state:"):
        return _err(err, 409)
    if err.startswith("invalid_platforms:"):
        return _err(err, 400)
    if err == "confirmation_required":
        return _err(err, 400)
    return _err(err, 502)


def internal_social_proposal_action(proposal_id: str, action: str):
    if not _authorized():
        return _deny()
    body = _json_body()
    try:
        if action in ("apply", "ignore"):
            item, already, err = _apply_proposal(SOCIAL_PROPOSALS_URL, proposal_id, action, "social", SOCIAL_APPLY_DISPATCH_URL)
            if err:
                return _action_error_response(err)
            return _ok({"id": proposal_id, "status": "approved" if action == "apply" else "ignored", "already": already})
        if action == "reapprove":
            item, already, err, from_status = _reapprove_proposal(SOCIAL_PROPOSALS_URL, proposal_id, "social", body)
            if err:
                return _action_error_response(err)
            return _ok({"id": proposal_id, "action": action, "status": "pending", "from_status": from_status, "already": already, "note": str(body.get("note") or "").strip()[:500]})
        if action == "republish":
            item, already, err, from_status = _republish_proposal(SOCIAL_PROPOSALS_URL, proposal_id, "social", body)
            if err:
                return _action_error_response(err)
            return _ok({"id": (item or {}).get("id"), "action": action, "status": (item or {}).get("status"), "from_status": from_status, "already": already})
        if action == "retry":
            item, already, err, platforms, skipped = _retry_proposal(
                SOCIAL_PROPOSALS_URL, proposal_id, "social", SOCIAL_APPLY_DISPATCH_URL, body
            )
            if err:
                return _action_error_response(err)
            return _ok({"id": proposal_id, "action": action, "status": (item or {}).get("status"), "already": already, "platforms": platforms, "skipped_platforms": skipped})
        return _err("unknown_action", 400)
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
        items = _filter_items(
            _list_proposals(url),
            text_fields=("title", "id", "channel", "artist", "platform", "category"),
            default_status="pending",
        )
        page, meta = _paginate([_platform_view(item) for item in items], page_size=_MAX_PAGE_SIZE)
        return _ok({"items": page, **meta})
    except Exception as e:
        return _err(f"fetch_failed: {e}", 502)


def internal_youtube_proposal_action(kind: str, proposal_id: str, action: str):
    if not _authorized():
        return _deny()
    mapping = {"schedule": (YT_SCHEDULE_PROPOSALS_URL, YT_SCHEDULE_APPLY_DISPATCH_URL, "yt_schedule"), "playlist": (YT_PLAYLIST_PROPOSALS_URL, YT_PLAYLIST_APPLY_DISPATCH_URL, "yt_playlist"), "audit": (YT_PROPOSALS_URL, YT_APPLY_DISPATCH_URL, "yt_audit")}
    conf = mapping.get(kind)
    if not conf:
        return _err("unknown_kind", 400)
    url, dispatch_url, prefix = conf
    body = _json_body()
    try:
        if action in ("apply", "ignore"):
            item, already, err = _apply_proposal(url, proposal_id, action, prefix, dispatch_url)
            if err:
                return _action_error_response(err)
            return _ok({"id": proposal_id, "status": "approved" if action == "apply" else "ignored", "already": already})
        if action == "reapprove":
            item, already, err, from_status = _reapprove_proposal(url, proposal_id, prefix, body)
            if err:
                return _action_error_response(err)
            return _ok({"id": proposal_id, "action": action, "status": "pending", "from_status": from_status, "already": already, "note": str(body.get("note") or "").strip()[:500]})
        if action == "republish":
            item, already, err, from_status = _republish_proposal(url, proposal_id, prefix, body)
            if err:
                return _action_error_response(err)
            return _ok({"id": (item or {}).get("id"), "action": action, "status": (item or {}).get("status"), "from_status": from_status, "already": already})
        if action == "retry":
            item, already, err, platforms, skipped = _retry_proposal(
                url, proposal_id, prefix, dispatch_url, body
            )
            if err:
                return _action_error_response(err)
            return _ok({"id": proposal_id, "action": action, "status": (item or {}).get("status"), "already": already, "platforms": platforms, "skipped_platforms": skipped})
        return _err("unknown_action", 400)
    except Exception as e:
        return _err(f"failed: {e}", 500)


def _yt_bulk_request(body: dict):
    """Valida il body del bulk YouTube della GUI: {action: apply|ignore, ids: string[]}.

    La conferma avviene nella GUI (SafeAction), quindi `confirm` non è richiesto
    qui; se presente deve comunque essere True per non ignorare un rifiuto esplicito.
    Ritorna (action, ids, errore).
    """
    if body.get("confirm") is False:
        return "", [], "confirmation_required"
    action = str(body.get("action") or "").strip().lower()
    if action not in ("apply", "ignore"):
        return action, [], "unknown_action"
    raw_ids = body.get("ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        return action, [], "missing_ids"
    ids = [str(item or "").strip() for item in raw_ids if str(item or "").strip()]
    if not ids:
        return action, [], "missing_ids"
    if len(set(ids)) > _BULK_MAX:
        return action, ids, f"too_many_ids:{_BULK_MAX}"
    return action, ids, None


def internal_youtube_proposals_bulk(kind: str):
    if not _authorized():
        return _deny()
    mapping = {"schedule": (YT_SCHEDULE_PROPOSALS_URL, YT_SCHEDULE_APPLY_DISPATCH_URL, "yt_schedule"), "playlist": (YT_PLAYLIST_PROPOSALS_URL, YT_PLAYLIST_APPLY_DISPATCH_URL, "yt_playlist"), "audit": (YT_PROPOSALS_URL, YT_APPLY_DISPATCH_URL, "yt_audit")}
    conf = mapping.get(kind)
    if not conf:
        return _err("unknown_kind", 400)
    url, dispatch_url, prefix = conf
    body = _json_body()
    action, ids, err = _yt_bulk_request(body)
    if err:
        return _err(err, 400)
    results = _bulk_proposal_action(
        url, ids, action, prefix, dispatch_url, body, blocked_apply_actions=("delete",)
    )
    applied = sum(1 for r in results if r.get("ok") and action == "apply")
    ignored = sum(1 for r in results if r.get("ok") and action == "ignore")
    return jsonify({
        "ok": True,
        "applied": applied,
        "ignored": ignored,
        "action": action,
        "requested": len(set(ids)),
        "results": results,
    }), 200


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
    return _ok({"channels": {"channel_b": {"configured": _safe_bool_env(channels.env_name("YT_REFRESH_TOKEN", "channel_b"))}, "channel_a": {"configured": _safe_bool_env(channels.env_name("YT_REFRESH_TOKEN", "channel_a"))}}, "oauth": {"clientConfigured": _safe_bool_env("YT_CLIENT_ID") and _safe_bool_env("YT_CLIENT_SECRET"), "stateSecretConfigured": _safe_bool_env("YT_OAUTH_STATE_SECRET")}})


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
    base = str(os.environ.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if not base:
        return _err("missing_public_base_url", 500)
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


# --- Inbox commenti: riusa lo stato di pending_comment_replies.json e il job
# --- send_comment_reply.yml già esistente (nessuna nuova logica di invio).
_COMMENT_ACTIONS = ("draft", "approve", "ignore", "spam", "regenerate")
_COMMENT_APPROVE_FROM = {"pending", "draft", "error", "failed"}
_COMMENT_AUDIT_FIELDS = ("author", "original_comment", "reply_text", "id", "reason_it", "video_id", "url", "tone")
# Deve restare allineato a COMMENT_TONES in web/src/lib/comments-model.ts.
_COMMENT_TONES = ("auto", "amichevole", "professionale", "ironico", "entusiasta")
_COMMENT_TONES_SET = frozenset(_COMMENT_TONES)


def _comment_items() -> list[dict]:
    return [item for item in (_load_json(PENDING_REPLIES_URL) or []) if isinstance(item, dict)]


def _comment_status(item: dict) -> str:
    return str(item.get("status") or "pending").strip().lower()


def _comment_tone(item: dict) -> str:
    """Tono effettivo della bozza: default `auto` per i record storici."""
    tone = str(item.get("tone") or "auto").strip().lower()
    return tone if tone in _COMMENT_TONES_SET else "auto"


def _comment_view(item: dict) -> dict:
    view = dict(item)
    when = _item_when(item)
    if when and not view.get("created_at"):
        view["created_at"] = when.isoformat()
    status = _comment_status(item)
    view["status"] = status
    view["tone"] = _comment_tone(item)
    view["audit_log"] = item.get("audit_log") if isinstance(item.get("audit_log"), list) else []
    view["can"] = {
        "draft": status not in ("approved", "sent"),
        "approve": status in _COMMENT_APPROVE_FROM,
        "ignore": status not in ("discarded", "spam", "sent"),
        "spam": status != "spam",
    }
    return view


def _mutate_comment(comment_id: str, mutator, message: str):
    return _mutate(PENDING_REPLIES_URL, mutator, message)


def _comment_send_state(item: dict) -> str:
    return str(item.get("send_state") or "").strip().lower()


def _send_dispatching_is_stale(item: dict) -> bool:
    when = _parse_when(item.get("send_requested_at"))
    if not when:
        return True
    return (datetime.now(timezone.utc) - when).total_seconds() >= _RETRY_CLAIM_TTL


def _restore_comment_status(comment_id: str, previous: str, request_id: str) -> None:
    """Ripristina lo stato e segna l'invio come fallito (mai 'approved' muto)."""
    def _mut(items):
        for item in items:
            if str(item.get("id")) != comment_id:
                continue
            item["status"] = previous
            item["send_state"] = "error"
            item["send_state_at"] = _now_iso()
            _append_audit(item, "approve_failed", from_status="approved", to_status=previous, request_id=request_id)
            return (item, False), True
        return (None, False), False

    try:
        _mutate_comment(comment_id, _mut, f"Restore comment reply {comment_id} to {previous}")
    except Exception as e:
        # Se anche il ripristino fallisce, send_state=dispatching resta e scade
        # dopo _RETRY_CLAIM_TTL: una nuova approve potrà ridispacciare.
        print(f"[internal_api] Ripristino stato commento {comment_id} fallito: {e}")


def _mark_comment_send_state(comment_id: str, state: str) -> None:
    def _mut(items):
        for item in items:
            if str(item.get("id")) != comment_id:
                continue
            item["send_state"] = state
            item["send_state_at"] = _now_iso()
            return (item, False), True
        return (None, False), False

    try:
        _mutate_comment(comment_id, _mut, f"Mark comment reply {comment_id} send_state={state}")
    except Exception as e:
        print(f"[internal_api] Aggiornamento send_state commento {comment_id} fallito: {e}")


def internal_comments():
    if not _authorized():
        return _deny()
    try:
        items = _filter_items(
            [item for item in reversed(_comment_items())],
            text_fields=_COMMENT_AUDIT_FIELDS,
        )
        page, meta = _paginate([_comment_view(item) for item in items])
        return _ok({"items": page, **meta})
    except Exception as e:
        return _err(f"fetch_failed: {e}", 502)


def internal_comment_detail(comment_id: str):
    if not _authorized():
        return _deny()
    try:
        item = next((x for x in _comment_items() if str(x.get("id")) == str(comment_id)), None)
    except Exception as e:
        return _err(f"fetch_failed: {e}", 502)
    if not item:
        return _err("not_found", 404)
    return _ok(_comment_view(item))


def internal_comment_action(comment_id: str, action: str):
    if not _authorized():
        return _deny()
    action = str(action or "").strip().lower()
    if action not in _COMMENT_ACTIONS:
        return _err("unknown_action", 400)
    body = _json_body()
    req_id = _request_id(body)
    try:
        current = next((x for x in _comment_items() if str(x.get("id")) == str(comment_id)), None)
        if not current:
            return _err("not_found", 404)
        status = _comment_status(current)

        if action == "regenerate":
            if body.get("confirm") is not True:
                return _err("confirmation_required", 400)
            if status in ("approved", "sent"):
                return _err(f"invalid_state:{status}", 409)
            if current.get("regenerate_requested"):
                return _ok({"id": comment_id, "action": action, "status": status, "already": True, "regenerate_requested": True})
            claim_key = _idem_key("comment_regenerate", comment_id)
            acquired, _state = _claim("comment_regenerate", claim_key, ttl_seconds=600)
            if not acquired:
                return _ok({"id": comment_id, "action": action, "status": status, "already": True, "regenerate_requested": True})

            def _regenerate(items):
                for item in items:
                    if str(item.get("id")) != str(comment_id):
                        continue
                    prev = _comment_status(item)
                    item["regenerate_requested"] = True
                    item["regenerate_requested_at"] = _now_iso()
                    item["updated_at"] = _now_iso()
                    _append_audit(item, "regenerate", from_status=prev, to_status=prev, request_id=req_id)
                    return (item, False), True
                return (None, False), False

            try:
                item, _already = _mutate_comment(comment_id, _regenerate, f"Request comment regeneration {comment_id}")
                if not item:
                    _release_claim("comment_regenerate", claim_key)
                    return _err("not_found", 404)
                disp = wh._http_post(
                    COMMENTS_MONITOR_DISPATCH_URL,
                    headers=wh._gh_headers(),
                    json={"ref": "main", "inputs": {"notify_if_empty": "false"}},
                    timeout=10,
                )
                if disp.status_code not in (200, 201, 202, 204):
                    _release_claim("comment_regenerate", claim_key)
                    return _err(f"dispatch_failed:{disp.status_code}", 502)
                _complete_claim("comment_regenerate", claim_key, ttl_seconds=600)
            except Exception as e:
                _release_claim("comment_regenerate", claim_key)
                return _err(f"failed: {e}", 500)
            return _ok({"id": comment_id, "action": action, "status": _comment_status(item), "already": False, "regenerate_requested": True})

        if action == "draft":
            text = str(body.get("reply_text") or "").strip()
            if not text:
                return _err("missing_reply_text", 400)
            if len(text) > 1000:
                return _err("reply_text_too_long", 400)
            if status in ("approved", "sent"):
                return _err(f"invalid_state:{status}", 409)
            raw_tone = body.get("tone")
            if raw_tone is None:
                # Tono omesso: mantiene quello già salvato (o `auto`).
                tone = _comment_tone(current)
            else:
                tone = str(raw_tone or "").strip().lower()
                if tone not in _COMMENT_TONES_SET:
                    return _err(f"invalid_tone:{tone or 'empty'}", 400)
            if (
                status == "draft"
                and str(current.get("reply_text") or "").strip() == text
                and _comment_tone(current) == tone
            ):
                return _ok({"id": comment_id, "action": action, "status": "draft", "from_status": status, "already": True, "tone": tone})
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]

            def _draft(items):
                for item in items:
                    if str(item.get("id")) != str(comment_id):
                        continue
                    prev = _comment_status(item)
                    item["reply_text"] = text
                    item["tone"] = tone
                    item["status"] = "draft"
                    item["updated_at"] = _now_iso()
                    _append_audit(item, "draft", from_status=prev, to_status="draft", request_id=req_id, detail=f"tone={tone} len={len(text)} sha={digest}")
                    return (item, False), True
                return (None, False), False

            item, _already = _mutate_comment(comment_id, _draft, f"Draft comment reply {comment_id}")
            if not item:
                return _err("not_found", 404)
            return _ok({"id": comment_id, "action": action, "status": "draft", "from_status": status, "already": False, "tone": tone})

        target = {"approve": "approved", "ignore": "discarded", "spam": "spam"}[action]
        send_state = _comment_send_state(current)

        # Un commento approvato ma mai dispacciato (errore o crash) può essere
        # ridispacciato in modo controllato; uno già dispacciato è un no-op.
        # Un claim in corso scaduto NON si reinvia in automatico: l'effetto esterno
        # potrebbe essere già avvenuto, quindi passa a unknown_sent per la verifica
        # manuale. Il reinvio è possibile solo con force_resend esplicito.
        force_resend = body.get("force_resend") is True
        redispatch = False
        in_flight_states = ("dispatching", "dispatched", "sending")
        if action == "approve":
            if status == "sent":
                return _ok({"id": comment_id, "action": action, "status": status, "from_status": status, "already": True})
            if status == "approved":
                if send_state == "unknown_sent":
                    if not force_resend:
                        return _ok({"id": comment_id, "action": action, "status": status, "from_status": status, "already": True, "pending": True, "manual_review": True, "send_state": send_state})
                    redispatch = True
                elif send_state == "error":
                    redispatch = True
                elif send_state in in_flight_states and _send_dispatching_is_stale(current):
                    if not force_resend:
                        _mark_comment_send_state(comment_id, "unknown_sent")
                        return _ok({"id": comment_id, "action": action, "status": status, "from_status": status, "already": True, "pending": True, "manual_review": True, "send_state": "unknown_sent"})
                    redispatch = True
                else:
                    return _ok({"id": comment_id, "action": action, "status": status, "from_status": status, "already": True, "pending": send_state in in_flight_states})
            elif status not in _COMMENT_APPROVE_FROM:
                return _err(f"invalid_state:{status}", 409)
        elif status == target:
            return _ok({"id": comment_id, "action": action, "status": status, "from_status": status, "already": True})
        elif action == "ignore" and status == "sent":
            return _err(f"invalid_state:{status}", 409)

        claim_key = _idem_key("comment", comment_id, action)
        if action == "approve":
            acquired, _claim_state = _claim("comment_approve", claim_key, ttl_seconds=_RETRY_CLAIM_TTL)
            if not acquired:
                return _ok({"id": comment_id, "action": action, "status": status, "from_status": status, "already": True, "pending": True})

        def _mark(items):
            for item in items:
                if str(item.get("id")) != str(comment_id):
                    continue
                prev = _comment_status(item)
                if action == "approve":
                    if prev == "approved" and not redispatch:
                        return (item, True), False
                    item["status"] = "approved"
                    item["send_state"] = "dispatching"
                    item["send_requested_at"] = _now_iso()
                    item["updated_at"] = _now_iso()
                    _append_audit(
                        item,
                        "approve_retry" if prev == "approved" else "approve",
                        from_status=prev,
                        to_status="approved",
                        request_id=req_id,
                    )
                    return (item, False), True
                if prev == target:
                    return (item, True), False
                item["status"] = target
                item["updated_at"] = _now_iso()
                _append_audit(item, action, from_status=prev, to_status=target, request_id=req_id)
                return (item, False), True
            return (None, False), False

        try:
            item, already = _mutate_comment(comment_id, _mark, f"Comment reply {comment_id} {action}")
        except Exception:
            if action == "approve":
                _release_claim("comment_approve", claim_key)
            raise
        if not item:
            if action == "approve":
                _release_claim("comment_approve", claim_key)
            return _err("not_found", 404)
        if action != "approve":
            return _ok({"id": comment_id, "action": action, "status": target, "from_status": status, "already": bool(already)})

        if already:
            _release_claim("comment_approve", claim_key)
            return _ok({"id": comment_id, "action": action, "status": "approved", "from_status": status, "already": True})

        try:
            disp = wh._http_post(
                wh.SEND_REPLY_DISPATCH_URL,
                headers=wh._gh_headers(),
                json={"ref": "main", "inputs": {"reply_id": comment_id}},
                timeout=10,
            )
        except Exception:
            _restore_comment_status(comment_id, status, req_id)
            _release_claim("comment_approve", claim_key)
            raise
        if disp.status_code not in (200, 201, 202, 204):
            _restore_comment_status(comment_id, status, req_id)
            _release_claim("comment_approve", claim_key)
            return _err(f"dispatch_failed:{disp.status_code}", 502)
        _mark_comment_send_state(comment_id, "dispatched")
        _complete_claim("comment_approve", claim_key)
        return _ok({"id": comment_id, "action": action, "status": "approved", "from_status": status, "already": False, "dispatched": True, "send_state": "dispatched"})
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
        filtered = _filter_items(
            [x for x in reversed(items) if isinstance(x, dict)],
            text_fields=("name", "email", "id", "channel", "artist"),
            platform_field=None,
            channel_field=None,
            category_field=None,
        )
        page, meta = _paginate(filtered, page_size=_MAX_PAGE_SIZE)
        return _ok({"items": page, **meta})
    except Exception as e:
        return _err(f"fetch_failed: {e}", 502)


def register_internal_routes(app):
    app.register_error_handler(IdempotencyUnavailable, lambda _exc: _err("idempotency_unavailable", 503))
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
    app.add_url_rule("/api/internal/comments", "internal_comments", internal_comments, methods=["GET"])
    app.add_url_rule("/api/internal/comments/<comment_id>", "internal_comment_detail", internal_comment_detail, methods=["GET"])
    app.add_url_rule("/api/internal/comments/<comment_id>/<action>", "internal_comment_action", internal_comment_action, methods=["POST"])
    app.add_url_rule("/api/internal/music/ideas/<idea_id>/<action>", "internal_music_idea_action", internal_music_idea_action, methods=["POST"])
    app.add_url_rule("/api/internal/music/generate", "internal_music_generate", internal_music_generate, methods=["POST"])
    app.add_url_rule("/api/internal/music/translate", "internal_music_translate", internal_music_translate, methods=["POST"])
    app.add_url_rule("/api/internal/releases/<release_id>/launch", "internal_release_launch", internal_release_launch, methods=["POST"])
    app.add_url_rule("/api/internal/social/proposals/<proposal_id>/<action>", "internal_social_proposal_action", internal_social_proposal_action, methods=["POST"])
    app.add_url_rule("/api/internal/social/proposals/bulk", "internal_social_proposals_bulk", internal_social_proposals_bulk, methods=["POST"])
    app.add_url_rule("/api/internal/youtube/proposals/<kind>/<proposal_id>/<action>", "internal_youtube_proposal_action", internal_youtube_proposal_action, methods=["POST"])
    app.add_url_rule("/api/internal/youtube/proposals/<kind>/bulk", "internal_youtube_proposals_bulk", internal_youtube_proposals_bulk, methods=["POST"])
    app.add_url_rule("/api/internal/youtube/audit/run", "internal_youtube_audit_run", internal_youtube_audit_run, methods=["POST"])
    app.add_url_rule("/api/internal/tokens/refresh-link", "internal_tokens_refresh_link", internal_tokens_refresh_link, methods=["POST"])
    app.add_url_rule("/api/internal/costs/subscriptions/<sub_id>/status", "internal_costs_subscription_status", internal_costs_subscription_status, methods=["POST"])
    app.add_url_rule("/api/internal/mail/<kind>/<item_id>/<action>", "internal_mail_action", internal_mail_action, methods=["POST"])
