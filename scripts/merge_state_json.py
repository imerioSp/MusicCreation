#!/usr/bin/env python3
"""
Merge deterministico 3-way per i file JSON di stato runtime (0 token AI).
Usato sia da scripts/git_safe_push.sh durante conflitti di rebase sia dagli script
pr_conflict_resolver.py / pr_merge_watcher.py prima di salvare opencode_review_state.json.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    from core_utils import atomic_write_json
except ImportError:  # script copiato senza il resto del repository

    def atomic_write_json(path, data) -> None:
        target = Path(path)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=str(target.parent), delete=False, suffix=".tmp"
        ) as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
        os.replace(handle.name, target)

AUTO_MERGEABLE_STATE_FILES = {
    "opencode_review_state.json",
    "opencode_review_proposals.json",
    "seen_comments.json",
    "ai_usage_log.json",
    "ai_quality_history.json",
    "drive_social_proposals.json",
    "drive_social_history.json",
    "translation_quality_history.json",
    "history.json",
    "yt_audit_proposals.json",
    "social_audit_proposals.json",
    "yt_playlist_proposals.json",
    "yt_schedule_proposals.json",
    "pending_emails.json",
    "pending_unsubscribes.json",
    "pending_comment_replies.json",
    "curators_history.json",
    "curator_blacklist.json",
    "subscriptions.json",
    "distrokid_processed.json",
    "yt_audit_history.json",
    "scheduled_posts_queue.json",
    "prompts.json",
    "social_audit_prompts.json",
    "yt_audit_prompts.json",
    "gmail_prompts.json",
    "scheduler_profile.json",
    "system_prompts.json",
    "yt_launch_checks.json",
    "bot_command_usage.json",
}


def _iso_max(a: Any, b: Any) -> str:
    sa, sb = str(a or "").strip(), str(b or "").strip()
    return sa if sa >= sb else sb


def merge_opencode_state(base: dict | None, remote: dict | None, local: dict | None) -> dict:
    """
    Fonde 3-way `opencode_review_state.json`:
    - somma i delta reali dei contatori di `model_stats` (runs, successes, failures, tests_passed)
    - mantiene i timestamp ISO più recenti e `initialized = True` se attivo su uno dei rami
    """
    b = base if isinstance(base, dict) else {}
    r = remote if isinstance(remote, dict) else {}
    l = local if isinstance(local, dict) else {}

    merged = dict(r)
    merged["initialized"] = bool(r.get("initialized")) or bool(l.get("initialized"))

    b_tot = int(b.get("total_reviews") or 0)
    r_tot = int(r.get("total_reviews") or 0)
    l_tot = int(l.get("total_reviews") or 0)
    if b:
        merged["total_reviews"] = r_tot + max(0, l_tot - b_tot)
    else:
        merged["total_reviews"] = max(r_tot, l_tot)

    # Campi timestamp *_at -> sempre il più recente
    all_keys = set(r.keys()) | set(l.keys())
    for k in all_keys:
        if k.endswith("_at"):
            merged[k] = _iso_max(r.get(k), l.get(k))

    # Campi metadati review -> prende quelli del lato con last_review_at più recente
    r_rev_at = str(r.get("last_review_at") or "")
    l_rev_at = str(l.get("last_review_at") or "")
    prefer_local_meta = l_rev_at > r_rev_at
    for k in ("last_reviewed_sha", "last_mode", "model_used", "last_selection_reason"):
        if prefer_local_meta and l.get(k):
            merged[k] = l[k]
        elif not merged.get(k) and l.get(k):
            merged[k] = l[k]

    # Altre chiavi sconosciute presenti solo in local
    for k, v in l.items():
        if k not in merged and k != "model_stats":
            merged[k] = v

    # Deep-merge 3-way di model_stats
    b_stats = b.get("model_stats") if isinstance(b.get("model_stats"), dict) else {}
    r_stats = r.get("model_stats") if isinstance(r.get("model_stats"), dict) else {}
    l_stats = l.get("model_stats") if isinstance(l.get("model_stats"), dict) else {}
    merged_stats: dict[str, dict] = {}

    for mid in sorted(set(r_stats.keys()) | set(l_stats.keys())):
        rs = r_stats.get(mid) if isinstance(r_stats.get(mid), dict) else None
        ls = l_stats.get(mid) if isinstance(l_stats.get(mid), dict) else None
        bs = b_stats.get(mid) if isinstance(b_stats.get(mid), dict) else {}

        if rs is None and ls is not None:
            merged_stats[mid] = dict(ls)
            continue
        if ls is None and rs is not None:
            merged_stats[mid] = dict(rs)
            continue
        if rs is None or ls is None:
            continue

        b_runs = int(bs.get("runs") or 0)
        r_runs = int(rs.get("runs") or 0)
        l_runs = int(ls.get("runs") or 0)
        delta_runs = max(0, l_runs - b_runs) if bs else max(0, l_runs - r_runs)
        new_runs = r_runs + delta_runs if bs else max(r_runs, l_runs)

        def _merge_counter(field: str) -> int:
            bv = int(bs.get(field) or 0)
            rv = int(rs.get(field) or 0)
            lv = int(ls.get(field) or 0)
            if bs:
                return rv + max(0, lv - bv)
            return max(rv, lv)

        r_avg = float(rs.get("avg_duration_s") or 0.0)
        l_avg = float(ls.get("avg_duration_s") or 0.0)
        if new_runs > 0 and delta_runs > 0:
            new_avg = round(((r_avg * r_runs) + (l_avg * delta_runs)) / new_runs, 1)
        else:
            new_avg = l_avg if str(ls.get("last_used_at") or "") > str(rs.get("last_used_at") or "") else r_avg

        rec = dict(rs)
        rec["runs"] = new_runs
        rec["successes"] = min(new_runs, _merge_counter("successes"))
        rec["failures"] = min(new_runs, _merge_counter("failures"))
        rec["tests_passed"] = min(new_runs, _merge_counter("tests_passed"))
        rec["avg_duration_s"] = new_avg
        rec["last_used_at"] = _iso_max(rs.get("last_used_at"), ls.get("last_used_at"))
        rec["last_error_at"] = _iso_max(rs.get("last_error_at"), ls.get("last_error_at"))
        if str(ls.get("last_error_at") or "") >= str(rs.get("last_error_at") or "") and ls.get("last_error"):
            rec["last_error"] = ls["last_error"]
        merged_stats[mid] = rec

    merged["model_stats"] = merged_stats
    return merged


def merge_opencode_proposals(remote: list | None, local: list | None) -> list:
    """Unisce `opencode_review_proposals.json` per `id`, privilegiando stati conclusivi su `pending`."""
    status_rank = {"pending": 0, "error": 1, "skipped": 2, "applied": 3}
    by_id: dict[str, dict] = {}
    order: list[str] = []

    for src in (remote or [], local or []):
        if not isinstance(src, list):
            continue
        for item in src:
            if not isinstance(item, dict):
                continue
            pid = str(item.get("id") or "").strip()
            if not pid:
                continue
            if pid not in by_id:
                by_id[pid] = dict(item)
                order.append(pid)
            else:
                cur = by_id[pid]
                cur_r = status_rank.get(str(cur.get("status") or "pending").lower(), 0)
                new_r = status_rank.get(str(item.get("status") or "pending").lower(), 0)
                if new_r > cur_r or (
                    new_r == cur_r and str(item.get("applied_at") or "") > str(cur.get("applied_at") or "")
                ):
                    by_id[pid] = {**cur, **item}

    return [by_id[pid] for pid in order][-60:]


def merge_seen_comments(remote: dict | None, local: dict | None) -> dict:
    r = remote if isinstance(remote, dict) else {}
    l = local if isinstance(local, dict) else {}
    ids: list[str] = []
    seen: set[str] = set()
    for src in (r.get("ids") or [], l.get("ids") or []):
        for cid in src:
            s = str(cid)
            if s and s not in seen:
                seen.add(s)
                ids.append(s)
    return {**r, **l, "ids": ids[-1000:]}


def merge_usage_log(remote: list | None, local: list | None) -> list:
    items: list[dict] = []
    seen_keys: set[tuple[str, str]] = set()
    for src in (remote or [], local or []):
        if not isinstance(src, list):
            continue
        for row in src:
            if not isinstance(row, dict):
                continue
            key = (str(row.get("timestamp") or ""), str(row.get("script") or ""))
            if key not in seen_keys:
                seen_keys.add(key)
                items.append(row)
    items.sort(key=lambda x: str(x.get("timestamp") or ""))
    return items[-200:]


def merge_ai_quality_history(remote: dict | None, local: dict | None) -> dict:
    """Fonde `ai_quality_history.json` preservando le metriche più aggiornate di entrambi i rami."""
    r = remote if isinstance(remote, dict) else {}
    l = local if isinstance(local, dict) else {}

    def _merge_bucket(key: str) -> dict:
        rb = r.get(key) if isinstance(r.get(key), dict) else {}
        lb = l.get(key) if isinstance(l.get(key), dict) else {}
        out: dict = {}
        counter_fields = (
            "ok_runs",
            "schema_failures",
            "quality_rejections",
            "low_quality_runs",
            "high_latency_runs",
            "trimmed_runs",
        )
        for k in sorted(set(rb.keys()) | set(lb.keys())):
            rv = rb.get(k) if isinstance(rb.get(k), dict) else None
            lv = lb.get(k) if isinstance(lb.get(k), dict) else None
            if rv is None and lv is not None:
                out[k] = dict(lv)
            elif lv is None and rv is not None:
                out[k] = dict(rv)
            elif rv is not None and lv is not None:
                r_runs, l_runs = int(rv.get("runs") or 0), int(lv.get("runs") or 0)
                newer = lv if str(lv.get("last_used_at") or "") >= str(rv.get("last_used_at") or "") else rv
                rec = dict(newer)
                rec["runs"] = max(r_runs, l_runs)
                for field in counter_fields:
                    if field in rv or field in lv:
                        rec[field] = min(rec["runs"], max(int(rv.get(field) or 0), int(lv.get(field) or 0)))
                out[k] = rec
        return out

    recent_items: list[dict] = []
    seen = set()
    for src in (r.get("recent_runs") or [], l.get("recent_runs") or []):
        if not isinstance(src, list):
            continue
        for item in src:
            if not isinstance(item, dict):
                continue
            sig = (str(item.get("timestamp") or ""), str(item.get("model_id") or ""), str(item.get("prompt_hash") or ""))
            if sig not in seen:
                seen.add(sig)
                recent_items.append(item)
    recent_items.sort(key=lambda x: str(x.get("timestamp") or ""))

    return {
        "updated_at": _iso_max(r.get("updated_at"), l.get("updated_at")),
        "model_quality": _merge_bucket("model_quality"),
        "prompt_quality": _merge_bucket("prompt_quality"),
        "recent_runs": recent_items[-120:],
    }



def merge_translation_history(remote: dict | None, local: dict | None) -> dict:
    r = remote if isinstance(remote, dict) else {}
    l = local if isinstance(local, dict) else {}
    runs: list[dict] = []
    seen = set()
    for src in (r.get("runs") or [], l.get("runs") or []):
        if not isinstance(src, list):
            continue
        for item in src:
            if not isinstance(item, dict):
                continue
            sig = (str(item.get("timestamp") or ""), str(item.get("slug") or ""))
            if sig not in seen:
                seen.add(sig)
                runs.append(item)
    runs.sort(key=lambda x: str(x.get("timestamp") or ""))
    return {
        "updated_at": _iso_max(r.get("updated_at"), l.get("updated_at")),
        "runs": runs[-80:],
        "lessons": list(l.get("lessons") or r.get("lessons") or [])[-30:],
    }



def merge_drive_social_history(remote: dict | None, local: dict | None) -> dict:
    """Fonde `drive_social_history.json` per canzone preservando i publish per piattaforma più recenti."""
    r = remote if isinstance(remote, dict) else {}
    l = local if isinstance(local, dict) else {}
    merged: dict[str, dict] = {}

    for src in (r, l):
        for key, entry in src.items():
            if not isinstance(entry, dict):
                continue
            k = str(key)
            cur = merged.get(k)
            if cur is None:
                cur = dict(entry)
                cur["title"] = str(entry.get("title") or "")
                cur["published"] = {}
                merged[k] = cur
            elif entry.get("title"):
                cur["title"] = str(entry["title"])

            for extra_key, extra_val in entry.items():
                if extra_key not in ("title", "published"):
                    cur.setdefault(extra_key, extra_val)

            cur_pub = cur.get("published")
            if not isinstance(cur_pub, dict):
                cur_pub = {}
                cur["published"] = cur_pub
            published = entry.get("published")
            if not isinstance(published, dict):
                continue
            for plat, p_info in published.items():
                if plat not in cur_pub:
                    cur_pub[plat] = p_info
                elif isinstance(cur_pub[plat], dict) and isinstance(p_info, dict):
                    t_old = str(cur_pub[plat].get("at") or "")
                    t_new = str(p_info.get("at") or "")
                    if t_new >= t_old:
                        cur_pub[plat] = p_info
    return merged


def merge_drive_social_proposals(remote: list | None, local: list | None) -> list:
    """Unisce `drive_social_proposals.json` per `dedup_key`/`id`, privilegiando gli stati più avanzati."""
    status_rank = {"pending": 0, "error": 1, "skipped": 2, "applied": 3}
    r_list = remote if isinstance(remote, list) else []
    l_list = local if isinstance(local, list) else []
    by_key: dict[str, dict] = {}
    order: list[str] = []

    for item in [*r_list, *l_list]:
        if not isinstance(item, dict):
            continue
        k = str(item.get("dedup_key") or item.get("id") or "")
        if not k:
            continue
        prev = by_key.get(k)
        if prev is None:
            order.append(k)
            by_key[k] = dict(item)
            continue
        prev_rank = status_rank.get(str(prev.get("status") or "pending").lower(), 0)
        new_rank = status_rank.get(str(item.get("status") or "pending").lower(), 0)
        if new_rank >= prev_rank:
            by_key[k] = {**prev, **item}
    return [by_key[k] for k in order][-120:]




def _merge_ranked_records(
    remote: list | None,
    local: list | None,
    *,
    status_rank: dict[str, int],
    key_fields: tuple[str, ...] = ("id",),
    list_union_fields: tuple[str, ...] = (),
    max_items: int | None = None,
) -> list:
    """Unisce due liste JSON di record per chiave, privilegiando lo stato più avanzato e preservando arricchimenti."""
    r_list = remote if isinstance(remote, list) else []
    l_list = local if isinstance(local, list) else []
    by_key: dict[str, dict] = {}
    order: list[str] = []

    def _rec_key(item: dict) -> str:
        for kf in key_fields:
            val = str(item.get(kf) or "").strip()
            if val:
                return val
        return ""

    for item in [*r_list, *l_list]:
        if not isinstance(item, dict):
            continue
        k = _rec_key(item)
        if not k:
            continue
        prev = by_key.get(k)
        if prev is None:
            order.append(k)
            by_key[k] = dict(item)
            continue

        prev_rank = status_rank.get(str(prev.get("status") or "pending").lower(), 0)
        new_rank = status_rank.get(str(item.get("status") or "pending").lower(), 0)
        base, winner = (prev, item) if new_rank >= prev_rank else (item, prev)
        combined = dict(base)
        for fk, fv in winner.items():
            if fv is not None and fv != "" and fv != [] and fv != {}:
                combined[fk] = fv
            elif fk not in combined:
                combined[fk] = fv
        combined["status"] = winner.get("status", base.get("status"))

        for uf in list_union_fields:
            u_vals: list = []
            seen_u: set[str] = set()
            for src_dict in (prev, item):
                raw_u = src_dict.get(uf)
                if isinstance(raw_u, list):
                    for el in raw_u:
                        s_el = str(el)
                        if s_el and s_el not in seen_u:
                            seen_u.add(s_el)
                            u_vals.append(el)
            if u_vals:
                combined[uf] = u_vals
        by_key[k] = combined

    out = [by_key[k] for k in order]
    return out[-max_items:] if (max_items and len(out) > max_items) else out


def merge_history(remote: list | None, local: list | None) -> list:
    return _merge_ranked_records(
        remote,
        local,
        status_rank={
            "pending": 0,
            "rejected": 1,
            "approved": 2,
            "approved_grok": 2,
            "approved_auto": 2,
        },
        key_fields=("id",),
        list_union_fields=("youtube_video_ids",),
    )


def merge_yt_audit_proposals(remote: list | None, local: list | None) -> list:
    return _merge_ranked_records(
        remote,
        local,
        status_rank={
            "pending": 0,
            "expired": 1,
            "ignored": 1,
            "approved_meta": 2,
            "approved_thumb": 2,
            "approved_all": 2,
            "applied_meta": 3,
            "applied_thumb": 3,
            "applied_all": 3,
        },
        key_fields=("id",),
    )


def merge_generic_proposals(remote: list | None, local: list | None) -> list:
    return _merge_ranked_records(
        remote,
        local,
        status_rank={"pending": 0, "expired": 1, "ignored": 1, "error": 1, "approved": 2, "applied": 3},
        key_fields=("id",),
    )


def merge_pending_mails_or_replies(remote: list | None, local: list | None) -> list:
    return _merge_ranked_records(
        remote,
        local,
        status_rank={"pending": 0, "approved": 1, "discarded": 2, "sent": 2},
        key_fields=("id",),
    )


def merge_pending_unsubscribes(remote: list | None, local: list | None) -> list:
    return _merge_ranked_records(
        remote,
        local,
        status_rank={"pending": 0, "approved": 1, "kept": 2, "manual_link_sent": 2, "unsubscribed": 2},
        key_fields=("id",),
    )


def merge_curators_history(remote: list | None, local: list | None) -> list:
    r_list = remote if isinstance(remote, list) else []
    l_list = local if isinstance(local, list) else []
    outcome_rank = {"": 0, "other": 1, "rejected": 2, "paid_pitch_scam": 2, "needs_assets": 3, "positive_added": 4}
    by_k: dict[tuple[str, str], dict] = {}
    order: list[tuple[str, str]] = []
    for item in [*r_list, *l_list]:
        if not isinstance(item, dict):
            continue
        email_k = str(item.get("to_email") or item.get("email") or "").strip().lower()
        ref_k = str(item.get("id") or item.get("timestamp") or item.get("sent_at") or item.get("title") or "").strip()
        k = (email_k, ref_k)
        if not email_k and not ref_k:
            continue
        if k not in by_k:
            order.append(k)
            by_k[k] = dict(item)
        else:
            prev = by_k[k]
            pr = outcome_rank.get(str(prev.get("reply_outcome") or ""), 0)
            nr = outcome_rank.get(str(item.get("reply_outcome") or ""), 0)
            by_k[k] = {**prev, **item} if nr >= pr else {**item, **prev}
    return [by_k[k] for k in order]


def merge_curator_blacklist(remote: list | None, local: list | None) -> list:
    r_list = remote if isinstance(remote, list) else []
    l_list = local if isinstance(local, list) else []
    by_email: dict[str, dict] = {}
    order: list[str] = []
    for item in [*r_list, *l_list]:
        if not isinstance(item, dict):
            continue
        em = str(item.get("email") or item.get("to_email") or "").strip().lower()
        if not em:
            continue
        if em not in by_email:
            order.append(em)
            by_email[em] = dict(item)
        else:
            by_email[em] = {**by_email[em], **item}
    return [by_email[em] for em in order]


def _git_show_stage_json(stage: int, rel_path: str) -> Any:
    proc = subprocess.run(
        ["git", "show", f":{stage}:{rel_path}"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return None
    try:
        return json.loads(proc.stdout)
    except Exception:
        return None


def merge_state_data(name: str, base_obj: Any, remote_obj: Any, local_obj: Any) -> tuple[bool, Any]:
    """Merge 3-way in memoria; (False, None) se il file non è supportato."""
    if name == "opencode_review_state.json":
        return True, merge_opencode_state(base_obj, remote_obj, local_obj)
    if name == "opencode_review_proposals.json":
        return True, merge_opencode_proposals(remote_obj, local_obj)
    if name == "seen_comments.json":
        return True, merge_seen_comments(remote_obj, local_obj)
    if name == "ai_usage_log.json":
        return True, merge_usage_log(remote_obj, local_obj)
    if name == "ai_quality_history.json":
        return True, merge_ai_quality_history(remote_obj, local_obj)
    if name == "translation_quality_history.json":
        return True, merge_translation_history(remote_obj, local_obj)
    if name == "drive_social_history.json":
        return True, merge_drive_social_history(remote_obj, local_obj)
    if name == "drive_social_proposals.json":
        return True, merge_drive_social_proposals(remote_obj, local_obj)
    if name == "history.json":
        return True, merge_history(remote_obj, local_obj)
    if name == "yt_audit_proposals.json":
        return True, merge_yt_audit_proposals(remote_obj, local_obj)
    if name in ("social_audit_proposals.json", "yt_playlist_proposals.json", "yt_schedule_proposals.json"):
        return True, merge_generic_proposals(remote_obj, local_obj)
    if name in ("pending_emails.json", "pending_comment_replies.json"):
        return True, merge_pending_mails_or_replies(remote_obj, local_obj)
    if name == "pending_unsubscribes.json":
        return True, merge_pending_unsubscribes(remote_obj, local_obj)
    if name == "curators_history.json":
        return True, merge_curators_history(remote_obj, local_obj)
    if name == "curator_blacklist.json":
        return True, merge_curator_blacklist(remote_obj, local_obj)
    return False, None


def resolve_git_conflict_for_state_file(rel_path: str) -> bool:
    """Risolve in-place un conflitto git (stages :1:, :2:, :3:) per un file JSON di stato supportato."""
    name = Path(rel_path).name
    if name not in AUTO_MERGEABLE_STATE_FILES:
        return False

    base_obj = _git_show_stage_json(1, rel_path)
    remote_obj = _git_show_stage_json(2, rel_path)  # durante rebase :2: = upstream (origin/main)
    local_obj = _git_show_stage_json(3, rel_path)   # durante rebase :3: = commit locale rigiocato

    if remote_obj is None and local_obj is None:
        return False

    ok, merged = merge_state_data(name, base_obj, remote_obj, local_obj)
    if not ok:
        return False

    atomic_write_json(rel_path, merged)
    return True


def main() -> int:
    if len(sys.argv) < 2:
        print("Uso: merge_state_json.py <file_in_conflitto>", file=sys.stderr)
        return 2
    target = sys.argv[1]
    if resolve_git_conflict_for_state_file(target):
        print(f"✅ Conflitto JSON risolto automaticamente (3-way merge): {target}")
        return 0
    print(f"❌ Impossibile risolvere automaticamente: {target}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
