"""
Pulizia automatica dei deployment Vercel più vecchi di MIN_AGE_DAYS (default: 3 giorni).
0 token AI — usa solo le API REST ufficiali di Vercel e `requests`.

Regole di sicurezza:
- Non elimina MAI il deployment di produzione attualmente attivo (`targets.production.id`).
- Mantiene sempre almeno `KEEP_LATEST_PROD` (default: 2) deployment `production` in stato READY
  per ogni progetto, anche se più vecchi della soglia.
- Non elimina deployment in corso (`BUILDING`, `INITIALIZING`, `QUEUED`).
- Supporta `DRY_RUN=1` per simulare senza eseguire alcuna DELETE.
"""
from __future__ import annotations

import html
import os
import sys
import time
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core_utils import send_telegram_resilient

VERCEL_API_BASE = "https://api.vercel.com"
ACTIVE_BUILD_STATES = {"BUILDING", "INITIALIZING", "QUEUED"}


def _env_bool(name: str, default: bool = False) -> bool:
    raw = str(os.environ.get(name, "")).strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def _env_int(name: str, default: int, *, min_val: int = 0) -> int:
    try:
        return max(min_val, int(str(os.environ.get(name, str(default))).strip()))
    except (TypeError, ValueError):
        return default


def _vercel_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


def _with_team(params: dict[str, Any], team_id: str) -> dict[str, Any]:
    out = dict(params)
    if team_id:
        out["teamId"] = team_id
    return out


def _extract_protected_ids_from_project(proj: dict[str, Any]) -> set[str]:
    protected: set[str] = set()
    targets = proj.get("targets")
    if isinstance(targets, dict):
        prod = targets.get("production")
        if isinstance(prod, dict):
            pid = str(prod.get("id") or prod.get("uid") or "").strip()
            if pid:
                protected.add(pid)
    return protected


def list_target_projects(
    token: str,
    *,
    team_id: str = "",
    explicit_project_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Ritorna lista di {id, name, protected_ids} da controllare."""
    headers = _vercel_headers(token)
    ids = [p.strip() for p in (explicit_project_ids or []) if p and p.strip()]
    projects: list[dict[str, Any]] = []

    if ids:
        for pid in ids:
            r = requests.get(
                f"{VERCEL_API_BASE}/v9/projects/{pid}",
                headers=headers,
                params=_with_team({}, team_id),
                timeout=15,
            )
            r.raise_for_status()
            proj = r.json() or {}
            projects.append({
                "id": str(proj.get("id") or pid),
                "name": str(proj.get("name") or pid),
                "protected_ids": _extract_protected_ids_from_project(proj),
            })
        return projects

    until: int | None = None
    for _ in range(10):
        params: dict[str, Any] = {"limit": 100}
        if until is not None:
            params["until"] = until
        r = requests.get(
            f"{VERCEL_API_BASE}/v9/projects",
            headers=headers,
            params=_with_team(params, team_id),
            timeout=15,
        )
        r.raise_for_status()
        data = r.json() or {}
        for proj in data.get("projects") or []:
            if not isinstance(proj, dict):
                continue
            pid = str(proj.get("id") or "").strip()
            if not pid:
                continue
            projects.append({
                "id": pid,
                "name": str(proj.get("name") or pid),
                "protected_ids": _extract_protected_ids_from_project(proj),
            })
        nxt = (data.get("pagination") or {}).get("next")
        if not nxt or nxt == until:
            break
        until = int(nxt)
    return projects


def list_project_deployments(
    token: str,
    project_id: str,
    *,
    team_id: str = "",
    max_pages: int = 10,
) -> list[dict[str, Any]]:
    """Recupera i deployment del progetto (dal più recente al più vecchio)."""
    headers = _vercel_headers(token)
    out: list[dict[str, Any]] = []
    until: int | None = None

    for _ in range(max_pages):
        params: dict[str, Any] = {"projectId": project_id, "limit": 100}
        if until is not None:
            params["until"] = until
        r = requests.get(
            f"{VERCEL_API_BASE}/v6/deployments",
            headers=headers,
            params=_with_team(params, team_id),
            timeout=20,
        )
        r.raise_for_status()
        data = r.json() or {}
        batch = data.get("deployments") or []
        if not batch:
            break
        for d in batch:
            if isinstance(d, dict):
                out.append(d)
        nxt = (data.get("pagination") or {}).get("next")
        if not nxt or nxt == until:
            break
        until = int(nxt)
    return out


def select_deployments_to_delete(
    deployments: list[dict[str, Any]],
    *,
    now_ms: int,
    min_age_days: int = 3,
    keep_latest_prod: int = 2,
    protected_ids: set[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Seleziona in modo deterministico i deployment eliminabili rispettando tutte le safety guard."""
    cutoff_ms = int(now_ms) - int(min_age_days) * 86_400 * 1000
    protected = set(protected_ids or set())

    def _created_ms(d: dict[str, Any]) -> int:
        raw = d.get("created") or d.get("createdAt") or 0
        try:
            return int(raw)
        except (TypeError, ValueError):
            return 0

    ordered = sorted(deployments, key=_created_ms, reverse=True)

    # Protegge sempre gli ultimi `keep_latest_prod` deployment production READY
    prod_kept = 0
    for d in ordered:
        uid = str(d.get("uid") or d.get("id") or "").strip()
        target = str(d.get("target") or "").strip().lower()
        state = str(d.get("readyState") or d.get("state") or "").strip().upper()
        if uid and target == "production" and state == "READY":
            if prod_kept < max(1, int(keep_latest_prod)):
                protected.add(uid)
                prod_kept += 1

    to_delete: list[dict[str, Any]] = []
    stats = {"protected": 0, "too_recent": 0, "active_build": 0}

    for d in ordered:
        uid = str(d.get("uid") or d.get("id") or "").strip()
        if not uid:
            continue
        state = str(d.get("readyState") or d.get("state") or "").strip().upper()
        if uid in protected:
            stats["protected"] += 1
            continue
        if state in ACTIVE_BUILD_STATES:
            stats["active_build"] += 1
            continue
        created_ms = _created_ms(d)
        if created_ms <= 0 or created_ms > cutoff_ms:
            stats["too_recent"] += 1
            continue
        to_delete.append(d)

    return to_delete, stats


def delete_deployment(token: str, uid: str, *, team_id: str = "") -> tuple[bool, str]:
    headers = _vercel_headers(token)
    url = f"{VERCEL_API_BASE}/v13/deployments/{uid}"
    for attempt in range(2):
        try:
            r = requests.delete(url, headers=headers, params=_with_team({}, team_id), timeout=15)
            if r.status_code in (200, 202, 204, 404):
                return True, f"HTTP {r.status_code}"
            if r.status_code == 429 and attempt == 0:
                retry_after = min(10, int(r.headers.get("Retry-After") or 2))
                time.sleep(retry_after)
                continue
            return False, f"HTTP {r.status_code}"
        except Exception as exc:
            return False, type(exc).__name__
    return False, "HTTP 429"


def run_cleanup(
    *,
    token: str | None = None,
    team_id: str | None = None,
    project_ids: list[str] | None = None,
    min_age_days: int | None = None,
    keep_latest_prod: int | None = None,
    dry_run: bool | None = None,
    max_deletes: int | None = None,
    now_ms: int | None = None,
) -> dict[str, Any]:
    tok = str(token if token is not None else os.environ.get("VERCEL_TOKEN", "")).strip()
    if not tok:
        raise RuntimeError("VERCEL_TOKEN non configurato nei GitHub Actions Secrets.")

    tid = str(team_id if team_id is not None else os.environ.get("VERCEL_TEAM_ID", "")).strip()
    if project_ids is None:
        raw_pids = (
            os.environ.get("VERCEL_PROJECT_IDS", "").strip()
            or os.environ.get("VERCEL_PROJECT_ID", "").strip()
        )
        pids = [x.strip() for x in raw_pids.split(",") if x.strip()]
    else:
        pids = [x.strip() for x in project_ids if x and x.strip()]

    days = int(min_age_days) if min_age_days is not None else _env_int("MIN_AGE_DAYS", 3, min_val=1)
    keep_prod = int(keep_latest_prod) if keep_latest_prod is not None else _env_int("KEEP_LATEST_PROD", 2, min_val=1)
    is_dry = bool(dry_run) if dry_run is not None else _env_bool("DRY_RUN", False)
    cap = int(max_deletes) if max_deletes is not None else _env_int("MAX_DELETES_PER_RUN", 150, min_val=1)
    cur_ms = int(now_ms) if now_ms is not None else int(time.time() * 1000)

    projects = list_target_projects(tok, team_id=tid, explicit_project_ids=pids)
    summary_projects: list[dict[str, Any]] = []
    total_deleted = 0
    total_would_delete = 0
    total_errors = 0

    for proj in projects:
        deploys = list_project_deployments(tok, proj["id"], team_id=tid)
        candidates, stats = select_deployments_to_delete(
            deploys,
            now_ms=cur_ms,
            min_age_days=days,
            keep_latest_prod=keep_prod,
            protected_ids=proj.get("protected_ids"),
        )
        p_deleted = 0
        p_errors = 0
        for d in candidates:
            if (total_deleted + total_would_delete) >= cap:
                break
            uid = str(d.get("uid") or d.get("id") or "").strip()
            if is_dry:
                total_would_delete += 1
                p_deleted += 1
                continue
            ok, _detail = delete_deployment(tok, uid, team_id=tid)
            if ok:
                total_deleted += 1
                p_deleted += 1
            else:
                total_errors += 1
                p_errors += 1

        summary_projects.append({
            "id": proj["id"],
            "name": proj["name"],
            "scanned": len(deploys),
            "candidates": len(candidates),
            "deleted": p_deleted,
            "errors": p_errors,
            "protected": stats["protected"],
        })

    return {
        "dry_run": is_dry,
        "min_age_days": days,
        "keep_latest_prod": keep_prod,
        "projects": summary_projects,
        "total_deleted": total_deleted,
        "total_would_delete": total_would_delete,
        "total_errors": total_errors,
    }


def format_telegram_summary(res: dict[str, Any]) -> str:
    is_dry = bool(res.get("dry_run"))
    days = int(res.get("min_age_days") or 3)
    verb = "Da eliminare (DRY-RUN)" if is_dry else "Eliminati"
    tot = int(res.get("total_would_delete") if is_dry else res.get("total_deleted") or 0)
    errs = int(res.get("total_errors") or 0)

    icon = "🧪" if is_dry else ("⚠️" if errs else "🧹")
    lines = [
        f"{icon} <b>Pulizia Deploy Vercel (&gt;{days}gg)</b>",
        f"• <b>{verb}:</b> {tot} | <b>Errori:</b> {errs}",
        "",
    ]
    for p in res.get("projects") or []:
        name = html.escape(str(p.get("name") or p.get("id") or "?"))
        lines.append(
            f"• <b>{name}</b>: {p.get('deleted', 0)}/{p.get('candidates', 0)} rimossi "
            f"(scansionati {p.get('scanned', 0)}, protetti {p.get('protected', 0)})"
        )
    return "\n".join(lines)


def main() -> int:
    res = run_cleanup()
    msg = format_telegram_summary(res)
    print(msg)

    notify_if_empty = _env_bool("NOTIFY_IF_EMPTY", False)
    should_notify = (
        res["dry_run"]
        or res["total_deleted"] > 0
        or res["total_errors"] > 0
        or notify_if_empty
    )
    if should_notify:
        send_telegram_resilient(msg, log_prefix="CleanupVercelDeployments")
    return 0 if res["total_errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
