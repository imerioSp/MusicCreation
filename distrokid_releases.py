"""Parsing e tracciamento delle release DistroKid."""

import channels
import hashlib
import re
import time
import unicodedata
import urllib.parse

import gmail_accounts

STORE_PATTERNS = {
    "spotify": ("open.spotify.com", "spotify"),
    "apple_music": ("apple music",),
    "itunes": ("itunes",),
    "amazon": ("amazon music", "amazon"),
    "youtube_music": ("youtube music",),
    "tiktok": ("tiktok",),
    "deezer": ("deezer",),
    "tidal": ("tidal",),
}

SPOTIFY_URL_RE = re.compile(
    r"https?://open\.spotify\.com/(?:intl-[a-z]{2}/)?(?:album|track)/[A-Za-z0-9]+",
    re.IGNORECASE,
)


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


def _detect_stores_in_email(subj: str, body: str) -> list[str]:
    hay = f"{subj}\n{body[:1500]}".lower()
    found = []
    for store, kws in STORE_PATTERNS.items():
        if any(kw in hay for kw in kws):
            found.append(store)
    return found


def _extract_track_count(body: str) -> int:
    m = re.search(
        r"(?:Numero di brani|Number of tracks|Tracks|Brani)\s*:\s*(\d+)",
        body,
        re.IGNORECASE,
    )
    if m:
        try:
            return max(1, int(m.group(1)))
        except ValueError:
            pass
    return 1


def _extract_artist_and_title(email_rec: dict, subj: str, body: str) -> tuple[str, str]:
    artist_m = re.search(
        r"(?:Artista|Artist)\s*:\s*([^\n\*]+?)(?:\s+(?:Titolo|Album|Title|Numero|Tracks)|$)",
        body,
        re.IGNORECASE | re.MULTILINE,
    )
    title_m = re.search(
        r"(?:Titolo dell'album|Titolo|Album title|Title)\s*:\s*([^\n\*]+?)(?:\s+(?:Numero|Tracks|Questo|This)|$)",
        body,
        re.IGNORECASE | re.MULTILINE,
    )
    subj_quote = re.search(r'[?"]([^?"]{2,100})[?"]', subj)

    if artist_m:
        artist = artist_m.group(1).strip()
    elif channels.is_b(f"{email_rec.get('account', '')} {subj} {body[:400]}"):
        artist = channels.B()
    else:
        artist = channels.A()

    title = title_m.group(1).strip() if title_m else (subj_quote.group(1).strip() if subj_quote else "")
    is_channel_b = channels.is_b(artist)
    return (channels.B() if is_channel_b else channels.A()), title


def _contains_token_sequence(haystack: list[str], needle: list[str]) -> bool:
    """True se `needle` compare come sequenza contigua di token in `haystack`."""
    n = len(needle)
    if n == 0 or n > len(haystack):
        return False
    return any(haystack[i:i + n] == needle for i in range(len(haystack) - n + 1))


def promo_card_id(pc: dict | None) -> str:
    if not isinstance(pc, dict):
        return ""
    msg = str(pc.get("message_id") or "").strip()
    att = str(pc.get("attachment_id") or "").strip()
    if msg and att:
        return f"{msg}:{att}"
    return ""


def _score_promo_card(title: str, pc: dict) -> float:
    spaced_title = normalize_release_title(title)
    norm_title = re.sub(r"[^a-z0-9]+", "", spaced_title)
    if not norm_title:
        return -1.0
    spaced_subj = normalize_release_title(pc.get("subject", ""))
    spaced_fn = normalize_release_title(pc.get("decoded_filename", pc.get("filename", "")))
    norm_subj = re.sub(r"[^a-z0-9]+", "", spaced_subj)
    norm_fn = re.sub(r"[^a-z0-9]+", "", spaced_fn)
    title_tokens = spaced_title.split()

    score = -1.0
    # filename exact match (massimo)
    if norm_fn and norm_fn == norm_title:
        score = max(score, 100.0)
    if norm_subj and norm_subj == norm_title:
        score = max(score, 95.0)
    # contains forte
    short_title = len(norm_title) < 4
    if not short_title:
        needle = norm_title[:12]
        if norm_fn and (needle in norm_fn or (len(norm_fn) >= 6 and norm_fn in norm_title)):
            score = max(score, 80.0)
        if norm_subj and needle in norm_subj:
            score = max(score, 75.0)
    # token contigui (medio)
    if len(norm_title) >= 3 and title_tokens:
        if _contains_token_sequence(spaced_fn.split(), title_tokens):
            score = max(score, 70.0)
        if _contains_token_sequence(spaced_subj.split(), title_tokens):
            score = max(score, 65.0)
    # fallback corto
    if short_title and (norm_title == norm_subj or norm_title == norm_fn):
        score = max(score, 90.0)
    return score


def _match_promo_card(title: str, promo_cards: list[dict], used_card_ids: set[str] | None = None, release_detected_at: int | None = None) -> dict | None:
    used_card_ids = used_card_ids or set()
    candidates = []
    for pc in promo_cards or []:
        cid = promo_card_id(pc)
        if cid and cid in used_card_ids:
            continue
        score = _score_promo_card(title, pc)
        if score < 0:
            continue
        # preferisci card con data vicina/precedente (se disponibile)
        ts = int(pc.get("internal_ts") or pc.get("ts") or 0)
        proximity = 0
        if release_detected_at and ts:
            # preferisci <= release_detected_at e vicina
            delta = int(release_detected_at) - ts
            if delta >= 0:
                proximity = max(0, 100000 - delta)  # più vicina prima meglio
            else:
                proximity = max(0, 50000 + delta)   # futura un po' peggio
        candidates.append((score, proximity, ts, pc))

    if not candidates:
        return None
    # sort: score desc, proximity desc, ts desc
    candidates.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    best_score, _, _, best = candidates[0]
    # soglia minima
    if best_score < 65.0:
        return None
    # margine sul secondo
    if len(candidates) > 1:
        second_score = candidates[1][0]
        if (best_score - second_score) < 10.0:
            return None
    return {
        "account": best.get("account"),
        "message_id": best.get("message_id"),
        "filename": best.get("filename"),
        "attachment_id": best.get("attachment_id"),
        "promo_card_id": promo_card_id(best),
    }


def aggregate_distrokid_releases(all_emails: list[dict], used_promo_card_ids: set[str] | None = None) -> list[dict]:
    """
    Aggrega tutte le email DistroKid (multi-store, multi-traccia e Promo Card)
    in un elenco unificato di rilasci raggruppati per chiave canonica.
    """
    promo_cards = []
    for e in all_emails or []:
        if "distrokid.com" not in str(e.get("from", "")).lower():
            continue
        for att in (e.get("attachments") or []):
            fn = str(att.get("filename", ""))
            if fn.lower().endswith((".jpg", ".jpeg", ".png")):
                promo_cards.append({
                    "account": e.get("account"),
                    "message_id": e.get("message_id"),
                    "subject": e.get("subject", ""),
                    "filename": fn,
                    "decoded_filename": urllib.parse.unquote(fn),
                    "attachment_id": att.get("attachment_id"),
                    "internal_ts": e.get("internal_ts") or e.get("ts") or 0,
                })

    grouped: dict[str, dict] = {}
    order: list[str] = []
    alias_hints: dict[str, str] = {}

    for e in all_emails or []:
        if "distrokid.com" not in str(e.get("from", "")).lower():
            continue
        subj = str(e.get("subject", ""))
        body = str(e.get("full_text") or e.get("body") or "")
        stores = _detect_stores_in_email(subj, body)
        url_match = SPOTIFY_URL_RE.search(body)
        spotify_url = canonicalize_spotify_url(url_match.group(0)) if url_match else ""

        if not stores and not spotify_url:
            continue

        artist, title = _extract_artist_and_title(e, subj, body)
        if not title:
            if not spotify_url:
                continue
            title = subj

        is_channel_b = channels.is_b(artist)
        title_key = make_release_key(artist, title, spotify_url="")
        canonical_key = make_release_key(artist, title, spotify_url=spotify_url)
        # alias title-key -> canonical (spotify) quando disponibile
        alias_hints[title_key] = canonical_key
        rel_key = canonical_key
        track_count = _extract_track_count(body)

        if rel_key not in grouped:
            grouped[rel_key] = {
                "release_key": rel_key,
                "title_key": title_key,
                "source_account": e.get("account", ""),
                "sender_account": gmail_accounts.resolve_account("account4" if is_channel_b else "account3"),
                "artist": artist,
                "genre": "Phonk / Brazilian Funk / Drift Phonk" if is_channel_b else "Dance / EDM / Eurodance / Hard Techno / Glitchcore",
                "title": title,
                "track_count": track_count,
                "is_multi_track": track_count > 1,
                "spotify_url": spotify_url,
                "stores": list(dict.fromkeys(stores)),
                "promo_card": None,
                "detected_at": int(e.get("internal_ts") or e.get("ts") or 0) or int(time.time()),
            }
            order.append(rel_key)
        else:
            rec = grouped[rel_key]
            if track_count > rec["track_count"]:
                rec["track_count"] = track_count
                rec["is_multi_track"] = track_count > 1
            if spotify_url and not rec.get("spotify_url"):
                rec["spotify_url"] = spotify_url
                rec["source_account"] = e.get("account", rec.get("source_account", ""))
            for st in stores:
                if st not in rec["stores"]:
                    rec["stores"].append(st)
            # conserva title più informativo (più lungo) ma non cambia chiave
            if len(str(title)) > len(str(rec.get("title") or "")):
                rec["title"] = title

    # se esiste record spotify canonico e anche title-only, unisci title-only nel canonico
    for tkey, ckey in list(alias_hints.items()):
        if tkey == ckey:
            continue
        if tkey in grouped and ckey in grouped:
            src = grouped.pop(tkey)
            dst = grouped[ckey]
            dst["stores"] = list(dict.fromkeys((dst.get("stores") or []) + (src.get("stores") or [])))
            if not dst.get("spotify_url") and src.get("spotify_url"):
                dst["spotify_url"] = src["spotify_url"]
            if int(src.get("track_count") or 1) > int(dst.get("track_count") or 1):
                dst["track_count"] = int(src.get("track_count") or 1)
                dst["is_multi_track"] = dst["track_count"] > 1
            # keep order stable
            if tkey in order:
                order.remove(tkey)

    releases = []
    used = set(used_promo_card_ids or set())
    for key in order:
        if key not in grouped:
            continue
        rec = grouped[key]
        # don't reuse a card already assigned in this run
        card = _match_promo_card(rec.get("title", ""), promo_cards, used_card_ids=used, release_detected_at=rec.get("detected_at"))
        rec["promo_card"] = card
        if card and card.get("promo_card_id"):
            used.add(card["promo_card_id"])
        releases.append(rec)
    return releases


def detect_spotify_releases(all_emails: list[dict]) -> list[dict]:
    """Restituisce solo i rilasci aggregati che hanno gi? un link Spotify attivo."""
    return [r for r in aggregate_distrokid_releases(all_emails) if r.get("spotify_url")]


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
