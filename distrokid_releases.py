"""Tracciamento dello stato delle release DistroKid.

Il parsing delle email DistroKid e' stato rimosso insieme alla funzione Gmail.
Restano normalizzazione, migrazione e merge nello stato.
"""

import channels
import hashlib
import re
import time
import unicodedata
import urllib.parse


def normalize_release_title(title: str) -> str:
    s = unicodedata.normalize("NFKD", str(title or "")).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9]+", " ", s.lower())
    return " ".join(s.split())


def spotify_release_id(url: str) -> str:
    """Ritorna id canonico Spotify (spotify:album:<id> / spotify:track:<id>) o ''."""
    m = re.search(r"open\.spotify\.com/(?:intl-[a-z]{2}/)?(album|track)/([A-Za-z0-9]+)", str(url or ""), re.IGNORECASE)
    if not m:
        return ""
    return f"spotify:{m.group(1).lower()}:{m.group(2)}"


def title_hash(title: str, length: int = 10) -> str:
    norm = normalize_release_title(title)
    if not norm:
        return "0" * length
    return hashlib.sha1(norm.encode("utf-8"), usedforsecurity=False).hexdigest()[:length]


def make_release_key(artist: str, title: str, spotify_url: str = "") -> str:
    """Chiave release: preferisce id Spotify canonico; altrimenti canale::slug40::sha1_10."""
    spid = spotify_release_id(spotify_url)
    if spid:
        return spid
    ch = "channel_b" if channels.is_b(artist or "") else "channel_a"
    norm = normalize_release_title(title)
    slug = re.sub(r"[^a-z0-9]+", "_", norm).strip("_")[:40]
    return f"{ch}::{slug or 'untitled'}::{title_hash(title)}"


def canonicalize_spotify_url(url: str) -> str:
    if not url:
        return ""
    return re.sub(
        r"https?://open\.spotify\.com/(?:intl-[a-z]{2}/)?",
        "https://open.spotify.com/",
        url.strip(),
        flags=re.IGNORECASE,
    )




def promo_card_id(pc: dict | None) -> str:
    if not isinstance(pc, dict):
        return ""
    msg = str(pc.get("message_id") or "").strip()
    att = str(pc.get("attachment_id") or "").strip()
    if msg and att:
        return f"{msg}:{att}"
    return ""




def _is_new_state_format(dk_state: dict) -> bool:
    return isinstance(dk_state, dict) and isinstance(dk_state.get("releases"), dict) and isinstance(dk_state.get("aliases"), dict)


def ensure_state_shape(dk_state: dict) -> dict:
    """Normalizza in struttura {releases:{}, aliases:{}} mantenendo compatibilit?."""
    if not isinstance(dk_state, dict):
        return {"releases": {}, "aliases": {}}
    if _is_new_state_format(dk_state):
        dk_state.setdefault("releases", {})
        dk_state.setdefault("aliases", {})
        return dk_state
    # vecchio formato piatto: chiavi release -> record
    releases = {}
    for k, v in dk_state.items():
        if isinstance(v, dict):
            releases[str(k)] = v
    new_state = {"releases": releases, "aliases": {}}
    # replace contents in place for callers holding reference
    dk_state.clear()
    dk_state.update(new_state)
    return dk_state


def _merge_steps(dst: dict, src: dict) -> dict:
    ds = dst.setdefault("steps", {}) if isinstance(dst.get("steps"), dict) else {}
    if not isinstance(dst.get("steps"), dict):
        dst["steps"] = ds
    ss = src.get("steps") if isinstance(src.get("steps"), dict) else {}
    for k, v in ss.items():
        if isinstance(v, bool):
            ds[k] = bool(ds.get(k)) or v
        elif v and not ds.get(k):
            ds[k] = v
    # legacy flags
    if src.get("youtube_synced"):
        ds["youtube_synced"] = True
    if src.get("buffer_relaunched"):
        ds["buffer_instagram"] = True
        ds["buffer_threads"] = True
    if src.get("curators_proposed"):
        ds["curators_proposed"] = True
    return ds


def _merge_record(dst: dict, src: dict) -> bool:
    changed = False
    for field in ("spotify_url", "title", "artist", "source_account", "sender_account", "genre"):
        sv = src.get(field)
        if sv and not dst.get(field):
            dst[field] = sv
            changed = True
    # title: keep longer informative
    if len(str(src.get("title") or "")) > len(str(dst.get("title") or "")):
        dst["title"] = src.get("title")
        changed = True
    if int(src.get("track_count") or 1) > int(dst.get("track_count") or 1):
        dst["track_count"] = int(src.get("track_count") or 1)
        changed = True
    for st in (src.get("stores") or []):
        if st not in dst.setdefault("stores", []):
            dst["stores"].append(st)
            changed = True
    # promo card: keep existing, else take src
    if not dst.get("promo_card") and src.get("promo_card"):
        dst["promo_card"] = src.get("promo_card")
        changed = True
    if not dst.get("promo_card_id") and src.get("promo_card_id"):
        dst["promo_card_id"] = src.get("promo_card_id")
        changed = True
    # detected_at keep earliest
    da = int(dst.get("detected_at") or 0)
    sa = int(src.get("detected_at") or 0)
    if sa and (not da or sa < da):
        dst["detected_at"] = sa
        changed = True
    before = str(dst.get("steps"))
    _merge_steps(dst, src)
    if str(dst.get("steps")) != before:
        changed = True
    # keep alias history
    for ak in (src.get("alias_keys") or []):
        if ak not in dst.setdefault("alias_keys", []):
            dst["alias_keys"].append(ak)
            changed = True
    return changed


def _record_promo_id(rec: dict) -> str:
    pc = rec.get("promo_card") if isinstance(rec.get("promo_card"), dict) else None
    return str(rec.get("promo_card_id") or promo_card_id(pc) or "")


def migrate_distrokid_state(dk_state: dict, *, dry_run: bool = False) -> dict:
    """
    Migrazione one-shot: normalizza chiavi, aggiunge alias map, fonde duplicati.
    Non perde steps/detected_at. Restituisce report.
    """
    state = ensure_state_shape(dk_state)
    releases = state["releases"]
    aliases = state["aliases"]

    # build new releases mapping
    new_releases: dict[str, dict] = {}
    key_map: dict[str, str] = {}  # old -> canonical
    merged = 0

    # first pass: compute canonical key for each
    for old_key, rec in list(releases.items()):
        if not isinstance(rec, dict):
            continue
        surl = canonicalize_spotify_url(rec.get("spotify_url", ""))
        if surl:
            rec["spotify_url"] = surl
        artist = rec.get("artist", channels.A())
        title = rec.get("title", "")
        canonical = make_release_key(artist, title, spotify_url=surl)
        # if no spotify url but old key looks like spotify id, keep
        if not surl and str(old_key).startswith("spotify:"):
            canonical = str(old_key)
        # if old key was a spotify URL key
        if not surl and str(old_key).startswith("https://open.spotify.com/"):
            surl2 = canonicalize_spotify_url(str(old_key))
            rec["spotify_url"] = rec.get("spotify_url") or surl2
            canonical = make_release_key(artist, title, spotify_url=rec.get("spotify_url"))

        key_map[str(old_key)] = canonical
        aliases.setdefault(str(old_key), canonical)
        # also alias title-key form
        tkey = make_release_key(artist, title, spotify_url="")
        aliases.setdefault(tkey, canonical)

        rec.setdefault("alias_keys", [])
        if str(old_key) != canonical and str(old_key) not in rec["alias_keys"]:
            rec["alias_keys"].append(str(old_key))

        if canonical not in new_releases:
            nr = dict(rec)
            nr["release_key"] = canonical
            # ensure promo_card_id
            pid = _record_promo_id(nr)
            if pid:
                nr["promo_card_id"] = pid
                if isinstance(nr.get("promo_card"), dict):
                    nr["promo_card"].setdefault("promo_card_id", pid)
            new_releases[canonical] = nr
        else:
            _merge_record(new_releases[canonical], rec)
            merged += 1

    # second pass: merge by spotify_url duplicates (different keys)
    by_spotify: dict[str, str] = {}
    for k, rec in list(new_releases.items()):
        surl = canonicalize_spotify_url(rec.get("spotify_url", ""))
        spid = spotify_release_id(surl)
        if not spid:
            continue
        canon = spid
        if canon in new_releases and canon != k:
            _merge_record(new_releases[canon], rec)
            aliases[k] = canon
            del new_releases[k]
            merged += 1
            continue
        if surl in by_spotify and by_spotify[surl] != k:
            target = by_spotify[surl]
            if target in new_releases:
                _merge_record(new_releases[target], rec)
                aliases[k] = target
                del new_releases[k]
                merged += 1
                continue
        by_spotify[surl] = k
        # if key is not spotify id but has spotify id, move
        if k != canon:
            if canon not in new_releases:
                rec["release_key"] = canon
                new_releases[canon] = rec
                del new_releases[k]
                aliases[k] = canon
            else:
                _merge_record(new_releases[canon], rec)
                aliases[k] = canon
                del new_releases[k]
                merged += 1

    report = {
        "input_records": len(releases),
        "output_records": len(new_releases),
        "merged": merged,
        "aliases": len(aliases),
        "dry_run": bool(dry_run),
    }
    if not dry_run:
        dk_state.clear()
        dk_state["releases"] = new_releases
        dk_state["aliases"] = aliases
    return report


def merge_release_into_state(dk_state: dict, release: dict, legacy_processed_urls: set[str] | None = None) -> tuple[dict, bool]:
    """
    Aggiorna o crea il record granulare in distrokid_processed.json per il rilascio.
    Compatibile con vecchio formato piatto e nuovo formato {releases, aliases}.
    """
    legacy_processed_urls = legacy_processed_urls or set()
    state = ensure_state_shape(dk_state)
    releases = state["releases"]
    aliases = state["aliases"]

    # lazy migration if old keys present (spotify url keys etc.)? only when mixed
    # build lookup by alias
    surl = canonicalize_spotify_url(release.get("spotify_url", ""))
    artist = release.get("artist", channels.A())
    title = release.get("title", "")
    title_key = make_release_key(artist, title, spotify_url="")
    canonical = make_release_key(artist, title, spotify_url=surl)
    rel_key = canonical

    # resolve via aliases
    if rel_key not in releases:
        for k in (canonical, title_key, surl):
            if k and k in aliases and aliases[k] in releases:
                rel_key = aliases[k]
                break
    # resolve by existing spotify url match
    if rel_key not in releases and surl:
        for k, rec in releases.items():
            if isinstance(rec, dict) and canonicalize_spotify_url(rec.get("spotify_url", "")) == surl:
                rel_key = k
                break
    # resolve by old spotify-url key stored as record key
    if rel_key not in releases and surl and surl in releases:
        rel_key = surl

    changed = False

    # Migrazione eventuale vecchia voce indicizzata per spotify_url (compat)
    legacy_rec = None
    if rel_key not in releases and surl and surl in releases:
        legacy_rec = releases.pop(surl)
        aliases[surl] = rel_key

    # if we found an existing record under different key but same spotify url, merge into canonical
    if rel_key in releases and surl:
        spid = spotify_release_id(surl)
        if spid and rel_key != spid:
            # move to canonical spotify id
            old = releases.pop(rel_key)
            aliases[rel_key] = spid
            if spid in releases:
                _merge_record(releases[spid], old)
                rel_key = spid
                changed = True
            else:
                old["release_key"] = spid
                releases[spid] = old
                rel_key = spid
                changed = True

    if rel_key not in releases:
        # create
        was_legacy = bool(surl and surl in legacy_processed_urls)
        base = legacy_rec if isinstance(legacy_rec, dict) else {}
        releases[rel_key] = {
            "release_key": rel_key,
            "title": release.get("title", "") or base.get("title", ""),
            "artist": release.get("artist", "") or base.get("artist", ""),
            "spotify_url": surl or canonicalize_spotify_url(base.get("spotify_url", "")),
            "track_count": max(int(release.get("track_count") or 1), int(base.get("track_count") or 1)),
            "stores": list(dict.fromkeys((base.get("stores") or []) + (release.get("stores") or []))),
            "promo_card": release.get("promo_card") or base.get("promo_card"),
            "promo_card_id": promo_card_id(release.get("promo_card")) or _record_promo_id(base),
            "detected_at": int(base.get("detected_at") or release.get("detected_at") or time.time()),
            "alias_keys": [title_key] if title_key != rel_key else [],
            "steps": {
                "youtube_synced": bool((base.get("steps") or {}).get("youtube_synced") or base.get("youtube_synced")),
                "buffer_instagram": bool((base.get("steps") or {}).get("buffer_instagram") or base.get("buffer_relaunched") or was_legacy),
                "buffer_threads": bool((base.get("steps") or {}).get("buffer_threads") or base.get("buffer_relaunched") or was_legacy),
                "curators_proposed": bool((base.get("steps") or {}).get("curators_proposed") or base.get("curators_proposed") or was_legacy),
            },
        }
        aliases[title_key] = rel_key
        if surl:
            aliases[surl] = rel_key
        changed = True
    elif legacy_rec:
        # merge legacy record into existing
        if _merge_record(releases[rel_key], legacy_rec):
            changed = True

    entry = releases[rel_key]
    steps = entry.setdefault("steps", {
        "youtube_synced": False,
        "buffer_instagram": False,
        "buffer_threads": False,
        "curators_proposed": False,
    })
    # normalize steps booleans + migrate legacy top-level flags
    for k in ("youtube_synced", "buffer_instagram", "buffer_threads", "curators_proposed"):
        steps.setdefault(k, False)
    if entry.get("youtube_synced") and not steps.get("youtube_synced"):
        steps["youtube_synced"] = True
        changed = True
    if entry.get("buffer_relaunched"):
        if not steps.get("buffer_instagram"):
            steps["buffer_instagram"] = True
            changed = True
        if not steps.get("buffer_threads"):
            steps["buffer_threads"] = True
            changed = True
    if entry.get("curators_proposed") and not steps.get("curators_proposed"):
        steps["curators_proposed"] = True
        changed = True

    # alias mapping
    if title_key:
        if aliases.get(title_key) != rel_key:
            aliases[title_key] = rel_key
            changed = True
    if surl:
        if aliases.get(surl) != rel_key:
            aliases[surl] = rel_key
            changed = True

    # merge fields
    if surl and not entry.get("spotify_url"):
        entry["spotify_url"] = surl
        changed = True
    # if this record got spotify url now, promote to spotify canonical key
    if surl:
        spid = spotify_release_id(surl)
        if spid and rel_key != spid:
            old = releases.pop(rel_key)
            aliases[rel_key] = spid
            if spid in releases:
                _merge_record(releases[spid], old)
                entry = releases[spid]
                rel_key = spid
                changed = True
            else:
                old["release_key"] = spid
                releases[spid] = old
                entry = releases[spid]
                rel_key = spid
                changed = True
            aliases[title_key] = rel_key
            aliases[surl] = rel_key

    if int(release.get("track_count") or 1) > int(entry.get("track_count") or 1):
        entry["track_count"] = int(release["track_count"])
        changed = True
    for st in (release.get("stores") or []):
        if st not in entry.setdefault("stores", []):
            entry["stores"].append(st)
            changed = True
    if release.get("promo_card") and not entry.get("promo_card"):
        entry["promo_card"] = release["promo_card"]
        entry["promo_card_id"] = promo_card_id(release.get("promo_card"))
        changed = True
    elif entry.get("promo_card") and not release.get("promo_card"):
        # Ripristina Promo Card ricevuta in un run precedente
        release["promo_card"] = entry["promo_card"]
        release["promo_card_id"] = _record_promo_id(entry)
    # ensure promo_card_id present
    pid = _record_promo_id(entry)
    if pid and entry.get("promo_card_id") != pid:
        entry["promo_card_id"] = pid
        changed = True

    if surl and surl in legacy_processed_urls and not steps.get("curators_proposed"):
        steps["curators_proposed"] = True
        changed = True

    return entry, changed


def _cli_migrate(path: str, dry_run: bool = False) -> int:
    import json, shutil, os
    from pathlib import Path
    p = Path(path)
    if not p.is_file():
        print(f"File non trovato: {p}")
        return 2
    raw = json.loads(p.read_text(encoding="utf-8"))
    backup = p.with_suffix(p.suffix + ".bak")
    if not dry_run:
        shutil.copy2(p, backup)
        print(f"Backup: {backup}")
    report = migrate_distrokid_state(raw, dry_run=dry_run)
    print(json.dumps(report, ensure_ascii=False))
    if not dry_run:
        p.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Stato migrato: {p}")
    return 0


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--migrate", action="store_true")
    ap.add_argument("--path", default="distrokid_processed.json")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if args.migrate:
        raise SystemExit(_cli_migrate(args.path, dry_run=args.dry_run))
    ap.print_help()
