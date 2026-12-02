import re
import time
import unicodedata
import urllib.parse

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


def make_release_key(artist: str, title: str) -> str:
    ch = "itphonk" if "itphonk" in str(artist or "").lower() else "spim"
    slug = re.sub(r"[^a-z0-9]+", "_", normalize_release_title(title)).strip("_")[:60]
    return f"{ch}::{slug or 'untitled'}"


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
    subj_quote = re.search(r'[«"]([^«"]{2,100})[»"]', subj)

    if artist_m:
        artist = artist_m.group(1).strip()
    elif "itphonk" in f"{email_rec.get('account', '')} {subj} {body[:400]}".lower():
        artist = "ItPhonk"
    else:
        artist = "spim ai project"

    title = title_m.group(1).strip() if title_m else (subj_quote.group(1).strip() if subj_quote else "")
    is_itphonk = "itphonk" in artist.lower()
    return ("ItPhonk" if is_itphonk else "spim ai project"), title


def _contains_token_sequence(haystack: list[str], needle: list[str]) -> bool:
    """True se `needle` compare come sequenza contigua di token in `haystack`."""
    n = len(needle)
    if n == 0 or n > len(haystack):
        return False
    return any(haystack[i:i + n] == needle for i in range(len(haystack) - n + 1))


def _match_promo_card(title: str, promo_cards: list[dict]) -> dict | None:
    spaced_title = normalize_release_title(title)
    norm_title = re.sub(r"[^a-z0-9]+", "", spaced_title)
    if not norm_title:
        return None
    short_title = len(norm_title) < 4
    needle = norm_title[:12]
    title_tokens = spaced_title.split()
    for pc in promo_cards:
        spaced_subj = normalize_release_title(pc.get("subject", ""))
        spaced_fn = normalize_release_title(pc.get("decoded_filename", ""))
        norm_subj = re.sub(r"[^a-z0-9]+", "", spaced_subj)
        norm_fn = re.sub(r"[^a-z0-9]+", "", spaced_fn)
        if short_title:
            matched = norm_title == norm_subj or norm_title == norm_fn
            if not matched and len(norm_title) >= 3:
                matched = (
                    _contains_token_sequence(spaced_subj.split(), title_tokens)
                    or _contains_token_sequence(spaced_fn.split(), title_tokens)
                )
        else:
            matched = needle in norm_subj or needle in norm_fn or (len(norm_fn) >= 6 and norm_fn in norm_title)
        if matched:
            return {
                "account": pc["account"],
                "message_id": pc["message_id"],
                "filename": pc["filename"],
                "attachment_id": pc["attachment_id"],
            }
    return None


def aggregate_distrokid_releases(all_emails: list[dict]) -> list[dict]:
    """
    Aggrega tutte le email DistroKid (multi-store, multi-traccia e Promo Card)
    in un elenco unificato di rilasci raggruppati per (canale, titolo).
    """
    promo_cards = []
    for e in all_emails or []:
        if "distrokid.com" not in str(e.get("from", "")).lower():
            continue
        for att in (e.get("attachments") or []):
            fn = str(att.get("filename", ""))
            if fn.lower().endswith((".jpg", ".jpeg", ".png")):
                promo_cards.append({
                    "account": e["account"],
                    "message_id": e["message_id"],
                    "subject": e.get("subject", ""),
                    "filename": fn,
                    "decoded_filename": urllib.parse.unquote(fn),
                    "attachment_id": att["attachment_id"],
                })

    grouped: dict[str, dict] = {}
    order: list[str] = []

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

        is_itphonk = "itphonk" in artist.lower()
        rel_key = make_release_key(artist, title)
        track_count = _extract_track_count(body)

        if rel_key not in grouped:
            grouped[rel_key] = {
                "release_key": rel_key,
                "source_account": e.get("account", ""),
                "sender_account": "itphonk0@gmail.com" if is_itphonk else "spimaiproject@gmail.com",
                "artist": artist,
                "genre": "Phonk / Brazilian Funk / Drift Phonk" if is_itphonk else "Dance / EDM / Eurodance / Hard Techno / Glitchcore",
                "title": title,
                "track_count": track_count,
                "is_multi_track": track_count > 1,
                "spotify_url": spotify_url,
                "stores": list(dict.fromkeys(stores)),
                "promo_card": None,
            }
            order.append(rel_key)
        else:
            rec = grouped[rel_key]
            if track_count > rec["track_count"]:
                rec["track_count"] = track_count
                rec["is_multi_track"] = track_count > 1
            if spotify_url and not rec["spotify_url"]:
                rec["spotify_url"] = spotify_url
                rec["source_account"] = e.get("account", rec["source_account"])
            for st in stores:
                if st not in rec["stores"]:
                    rec["stores"].append(st)

    releases = []
    for key in order:
        rec = grouped[key]
        rec["promo_card"] = _match_promo_card(rec["title"], promo_cards)
        releases.append(rec)
    return releases


def detect_spotify_releases(all_emails: list[dict]) -> list[dict]:
    """Restituisce solo i rilasci aggregati che hanno già un link Spotify attivo."""
    return [r for r in aggregate_distrokid_releases(all_emails) if r.get("spotify_url")]


def merge_release_into_state(dk_state: dict, release: dict, legacy_processed_urls: set[str] | None = None) -> tuple[dict, bool]:
    """
    Aggiorna o crea il record granulare in distrokid_processed.json per il rilascio.
    Migra automaticamente eventuali vecchie chiavi basate su spotify_url.
    """
    legacy_processed_urls = legacy_processed_urls or set()
    rel_key = release["release_key"]
    surl = release.get("spotify_url", "")
    changed = False

    # Migrazione eventuale vecchia voce indicizzata per spotify_url
    if rel_key not in dk_state and surl and surl in dk_state:
        old = dk_state.pop(surl)
        if isinstance(old, dict):
            old_buf = bool(old.get("buffer_relaunched"))
            dk_state[rel_key] = {
                "title": old.get("title") or release["title"],
                "artist": old.get("artist") or release["artist"],
                "spotify_url": surl,
                "track_count": max(int(old.get("track_count") or 1), int(release.get("track_count") or 1)),
                "stores": list(dict.fromkeys((old.get("stores") or []) + (release.get("stores") or []))),
                "promo_card": old.get("promo_card") or release.get("promo_card"),
                "detected_at": old.get("detected_at") or int(time.time()),
                "steps": {
                    "youtube_synced": bool(old.get("youtube_synced")),
                    "buffer_instagram": old_buf,
                    "buffer_threads": old_buf,
                    "curators_proposed": bool(old.get("curators_proposed")),
                },
            }
            changed = True

    if rel_key not in dk_state:
        was_legacy = bool(surl and surl in legacy_processed_urls)
        dk_state[rel_key] = {
            "title": release["title"],
            "artist": release["artist"],
            "spotify_url": surl,
            "track_count": int(release.get("track_count") or 1),
            "stores": list(release.get("stores") or []),
            "promo_card": release.get("promo_card"),
            "detected_at": int(time.time()),
            "steps": {
                "youtube_synced": False,
                "buffer_instagram": was_legacy,
                "buffer_threads": was_legacy,
                "curators_proposed": was_legacy,
            },
        }
        changed = True

    entry = dk_state[rel_key]
    steps = entry.setdefault("steps", {
        "youtube_synced": False,
        "buffer_instagram": False,
        "buffer_threads": False,
        "curators_proposed": False,
    })

    if surl and not entry.get("spotify_url"):
        entry["spotify_url"] = surl
        changed = True
    if int(release.get("track_count") or 1) > int(entry.get("track_count") or 1):
        entry["track_count"] = int(release["track_count"])
        changed = True
    for st in (release.get("stores") or []):
        if st not in entry.setdefault("stores", []):
            entry["stores"].append(st)
            changed = True
    if release.get("promo_card") and not entry.get("promo_card"):
        entry["promo_card"] = release["promo_card"]
        changed = True
    elif entry.get("promo_card") and not release.get("promo_card"):
        # Ripristina Promo Card ricevuta in un run precedente
        release["promo_card"] = entry["promo_card"]

    if surl and surl in legacy_processed_urls and not steps.get("curators_proposed"):
        steps["curators_proposed"] = True
        changed = True

    return entry, changed
