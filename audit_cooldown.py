"""
Regola condivisa di cooldown (>= 7 giorni) per tutti gli audit di MusicCreation:
video e post gia modificati/applicati/riprogrammati non vengono rianalizzati
per almeno 7 giorni.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from core_utils import load_json_safe
from state_paths import state_path

MIN_MODIFIED_COOLDOWN_DAYS = 7.0
MODIFIED_STATUS_PREFIXES = ("applied", "rescheduled", "modified", "published")
TIMESTAMP_KEYS = (
    "applied_at",
    "modified_at",
    "rescheduled_at",
    "updated_at",
    "published_at",
    "created_at",
)


def get_modified_cooldown_days(override_days: float | int | None = None) -> float:
    """Restituisce il cooldown in giorni, sempre garantito >= 7.0."""
    raw = override_days if override_days is not None else os.environ.get("AUDIT_MODIFIED_COOLDOWN_DAYS", "7")
    try:
        val = float(raw)
    except Exception:
        val = MIN_MODIFIED_COOLDOWN_DAYS
    return max(MIN_MODIFIED_COOLDOWN_DAYS, val)


def days_since_iso(iso_str: str, *, now_utc: datetime | None = None) -> float:
    if not iso_str:
        return 999.0
    try:
        dt = datetime.fromisoformat(str(iso_str).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ref = now_utc or datetime.now(timezone.utc)
        return max(0.0, (ref - dt).total_seconds() / 86400.0)
    except Exception:
        return 999.0


def is_modified_status(status: Any) -> bool:
    st = str(status or "").strip().lower()
    if not st:
        return False
    return any(st.startswith(pref) for pref in MODIFIED_STATUS_PREFIXES)


def extract_record_timestamp(rec: dict[str, Any]) -> str:
    for key in TIMESTAMP_KEYS:
        val = rec.get(key)
        if val:
            return str(val).strip()
    return ""


def _collect_nested_plan_video_ids(plan: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    if not isinstance(plan, dict):
        return found
    for section in ("add_to_existing", "new_playlists", "remove_from_playlists", "items"):
        entries = plan.get(section)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            vid = str(entry.get("video_id") or "").strip()
            if vid:
                found.add(vid)
            for vlist_key in ("video_ids", "videos"):
                vlist = entry.get(vlist_key)
                if isinstance(vlist, list):
                    for item in vlist:
                        if isinstance(item, str) and item.strip():
                            found.add(item.strip())
                        elif isinstance(item, dict):
                            iv = str(item.get("video_id") or item.get("id") or "").strip()
                            if iv:
                                found.add(iv)
    return found


def extract_modified_ids(
    data: Any,
    *,
    id_keys: tuple[str, ...] = ("video_id", "post_id", "target_id", "dedup_key"),
    cooldown_days: float | None = None,
    require_modified_status: bool = True,
    now_utc: datetime | None = None,
) -> set[str]:
    """
    Estrae gli ID di video/post modificati negli ultimi `cooldown_days` (>= 7) giorni
    da liste di proposte/code/history o dizionari history (es. drive_social_history.json).
    """
    min_days = get_modified_cooldown_days(cooldown_days)
    blocked: set[str] = set()

    if isinstance(data, list):
        for rec in data:
            if not isinstance(rec, dict):
                continue
            if require_modified_status and not is_modified_status(rec.get("status")):
                continue
            ts = extract_record_timestamp(rec)
            if days_since_iso(ts, now_utc=now_utc) >= min_days:
                continue

            for key in id_keys:
                val = str(rec.get(key) or "").strip()
                if val:
                    blocked.add(val)

            # Nested items (es. yt_schedule_proposals.json)
            items = rec.get("items")
            if isinstance(items, list):
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    for key in id_keys:
                        val = str(it.get(key) or "").strip()
                        if val:
                            blocked.add(val)

            # Nested playlist plan (es. yt_playlist_proposals.json)
            if "video_id" in id_keys or "target_id" in id_keys:
                plan = rec.get("plan")
                if isinstance(plan, dict):
                    blocked.update(_collect_nested_plan_video_ids(plan))

    elif isinstance(data, dict):
        for key_name, val in data.items():
            if not isinstance(val, dict):
                continue
            timestamps: list[str] = []
            top_ts = extract_record_timestamp(val)
            if top_ts:
                timestamps.append(top_ts)
            for sub in val.values():
                if isinstance(sub, dict):
                    sts = extract_record_timestamp(sub)
                    if sts:
                        timestamps.append(sts)
            if any(days_since_iso(t, now_utc=now_utc) < min_days for t in timestamps):
                if str(key_name or "").strip():
                    blocked.add(str(key_name).strip())
                for ik in id_keys:
                    iv = str(val.get(ik) or "").strip()
                    if iv:
                        blocked.add(iv)

    return blocked


def load_cross_audit_modified_ids(
    scope: str = "all",
    *,
    cooldown_days: float | None = None,
    now_utc: datetime | None = None,
) -> set[str]:
    """
    Carica gli ID modificati negli ultimi >= 7 giorni dagli altri file di stato dello stesso ambito
    ('youtube', 'social', 'all'). In TESTING=1 restituisce set vuoto per isolare i test unitari.
    """
    if os.environ.get("TESTING", "").strip() == "1":
        return set()

    min_days = get_modified_cooldown_days(cooldown_days)
    sources: list[tuple[str, tuple[str, ...], bool]] = []

    if scope in ("youtube", "all"):
        sources.extend([
            ("yt_audit_history.json", ("video_id",), False),
            ("yt_audit_proposals.json", ("video_id",), True),
            ("yt_playlist_proposals.json", ("video_id",), True),
            ("yt_schedule_proposals.json", ("video_id",), True),
            ("scheduled_posts_queue.json", ("target_id", "video_id"), True),
        ])
    if scope in ("social", "all"):
        sources.extend([
            ("social_audit_proposals.json", ("post_id", "target_id"), True),
            ("scheduled_posts_queue.json", ("target_id", "post_id"), True),
            ("drive_social_proposals.json", ("dedup_key", "video_id", "post_id"), True),
            ("drive_social_history.json", ("dedup_key", "video_id", "post_id"), False),
        ])

    blocked: set[str] = set()
    for fname, keys, req_status in sources:
        fpath = state_path(fname)
        data = load_json_safe(fpath, None)
        if data is None:
            continue
        blocked.update(
            extract_modified_ids(
                data,
                id_keys=keys,
                cooldown_days=min_days,
                require_modified_status=req_status,
                now_utc=now_utc,
            )
        )
    return blocked
