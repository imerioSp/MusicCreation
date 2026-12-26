"""Notifiche relative alla pubblicazione su Buffer."""

import channels
from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import smart_scheduler
import requests

BUFFER_API_URL = "https://api.buffer.com"
BUFFER_TOKEN_A = os.environ.get("BUFFER_API_TOKEN", "").strip()
BUFFER_TOKEN_B = channels.buffer_token("channel_b")
BUFFER_API_TOKEN = BUFFER_TOKEN_B if channels.is_b(os.environ.get("ARTIST_NAME", "")) else BUFFER_TOKEN_A
BUFFER_MODE = os.environ.get("BUFFER_MODE", "addToQueue").strip()  # addToQueue | saveAsDraft
FOLDER_NAME = os.environ.get("FOLDER_NAME", "").strip()
ARTIST = os.environ.get("ARTIST_NAME", "").strip() or channels.A()
SONG_NAME = os.environ.get("SONG_NAME", "").strip()
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

SPAM_HASHTAGS = {
    "#fyp", "#foryou", "#foryoupage", "#viral", "#viraltiktok",
    "#trending", "#explore", "#explorepage", "#reels", "#instagood",
}


_BUFFER_TOKEN_CTX: ContextVar[str | None] = ContextVar("buffer_api_token", default=None)


def get_active_buffer_token(api_token: str | None = None) -> str:
    explicit = str(api_token or "").strip()
    if explicit:
        return explicit
    ctx_tok = _BUFFER_TOKEN_CTX.get()
    if ctx_tok is not None and str(ctx_tok).strip():
        return str(ctx_tok).strip()
    return str(BUFFER_API_TOKEN or "").strip()


@contextmanager
def use_buffer_token(token: str):
    """Imposta il token Buffer nel contesto corrente (thread/async-safe) con reset garantito."""
    handle = _BUFFER_TOKEN_CTX.set(str(token or "").strip())
    try:
        yield
    finally:
        _BUFFER_TOKEN_CTX.reset(handle)


def buffer_graphql(
    query: str,
    variables: dict | None = None,
    retries: int = 3,
    *,
    api_token: str | None = None,
) -> dict:
    active_token = get_active_buffer_token(api_token)
    headers = {
        "Authorization": f"Bearer {active_token}",
        "Content-Type": "application/json",
    }
    payload = {"query": query}
    if variables:
        payload["variables"] = variables

    last_err = None
    for attempt in range(retries):
        try:
            r = requests.post(BUFFER_API_URL, json=payload, headers=headers, timeout=25)
            r.raise_for_status()
            try:
                data = r.json()
            except json.JSONDecodeError as exc:
                # Risposta non JSON (es. pagina HTML 502/Cloudflare): errore transitorio, va ritentato.
                raise RuntimeError(f"Risposta Buffer non JSON: {exc}") from exc
            if data.get("errors"):
                err_msg = f"Buffer GraphQL errors: {data['errors']}"
                if any(k in err_msg.lower() for k in ("got invalid value", "cannot query field", "unknown argument")):
                    raise ValueError(err_msg)
                raise RuntimeError(err_msg)
            return data.get("data", {})
        except ValueError:
            raise
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"Chiamata Buffer fallita dopo {retries} tentativi: {last_err}") from last_err


def get_buffer_channels() -> list[dict]:
    org_data = buffer_graphql("query { account { organizations { id name } } }")
    orgs = org_data.get("account", {}).get("organizations", [])
    if not orgs:
        return []

    org_id = orgs[0]["id"]
    ch_query = """
    query GetChannels($input: ChannelsInput!) {
      channels(input: $input) {
        id
        name
        service
      }
    }
    """
    ch_data = buffer_graphql(ch_query, {"input": {"organizationId": org_id}})
    buffer_channels = ch_data.get("channels", [])
    for ch in buffer_channels:
        ch["organizationId"] = org_id
    return buffer_channels


def get_buffer_scheduled_datetimes(org_id: str, channel_id: str) -> list[datetime]:
    """Legge da Buffer i post gia programmati sul canale per evitare accavallamenti nello stesso giorno."""
    if not org_id or not channel_id:
        return []
    query = """
    query GetScheduledPosts($input: PostsInput!) {
      posts(input: $input) {
        edges {
          node {
            id
            dueAt
          }
        }
      }
    }
    """
    try:
        data = buffer_graphql(
            query,
            {"input": {"organizationId": org_id, "filter": {"channelIds": [channel_id], "status": ["scheduled"]}}},
            retries=1,
        )
        edges = data.get("posts", {}).get("edges", [])
        booked = []
        for edge in edges:
            due = smart_scheduler.parse_utc_iso((edge.get("node") or {}).get("dueAt", ""))
            if due:
                booked.append(due)
        return sorted(booked)
    except Exception as e:
        print(f"[Buffer] Lettura backlog canale {channel_id} saltata ({e}), proseguo senza vincoli backlog.")
        return []




def drive_roots() -> list[str]:
    """Cartelle Drive radice da DRIVE_SOCIAL_ROOTS, default generico MusicCreation."""
    raw = os.environ.get("DRIVE_SOCIAL_ROOTS", "")
    roots = [part.strip() for part in raw.split(",") if part.strip()]
    return roots or ["MusicCreation"]


def drive_root() -> str:
    return drive_roots()[0]

def get_drive_files(folder_name: str) -> list[dict]:
    if not folder_name:
        return []
    cmd = ["rclone", "lsjson", f"gdrive:{drive_root()}/{folder_name}", "--files-only"]
    raw = subprocess.check_output(cmd, text=True, timeout=60)
    return json.loads(raw)


def drive_direct_url(folder_name: str, file_obj: dict) -> str:
    """Abilita la condivisione link via rclone (se necessario) e restituisce l'URL diretto per Buffer."""
    name = str((file_obj or {}).get("Name") or "").strip()
    file_id = str((file_obj or {}).get("ID") or "").strip()
    if not name or not file_id:
        return ""
    try:
        subprocess.run(
            ["rclone", "link", f"gdrive:{drive_root()}/{folder_name}/{name}"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except Exception:
        pass
    return f"https://drive.google.com/uc?export=download&id={file_id}"


def _drive_file_name(file_obj: dict) -> str:
    return str((file_obj or {}).get("Name") or "").strip().lower()


def find_drive_file(
    files: list[dict],
    keywords: tuple[str, ...],
    exts: tuple[str, ...],
    allow_fallback: bool = True,
) -> dict | None:
    entries = [f for f in files or [] if _drive_file_name(f)]
    for kw in keywords:
        for f in entries:
            name = _drive_file_name(f)
            if name.endswith(exts) and kw in name:
                return f
    if not allow_fallback:
        return None
    for f in entries:
        if _drive_file_name(f).endswith(exts):
            return f
    return None


def build_clip_b_copy(base_copy: str, service: str, title: str, artist: str) -> str:
    """Costruisce una caption alternativa (Part 2 / Drop alternativo) per la 2a clip social +4gg."""
    tags = re.findall(r"#\w+", str(base_copy or ""))
    tag_str = " ".join(tags[:5])
    if service.lower() == "tiktok":
        raw = (
            f"Part 2 di {title} ({artist}) — questo drop picchia ancora più forte! 🔥\n"
            f"Meglio Parte 1 o Parte 2? Scrivilo nei commenti e salva il suono!\n\n{tag_str}"
        )
    else:
        raw = (
            f"{title} — Parte 2 🔥 ({artist})\n"
            f"Quale drop preferisci tra Parte 1 e Parte 2? Salva questo Reel e mandalo a chi ama questo mood!\n\n{tag_str}"
        )
    return sanitize_social_copy(raw, service)


def get_youtube_url() -> str:
    yt_file = Path("output/youtube_links.txt")
    if not yt_file.is_file():
        return ""
    text = yt_file.read_text(encoding="utf-8")
    urls = re.findall(r"https?://(?:www\.)?(?:youtube\.com|youtu\.be)/\S+", text)
    if not urls:
        return ""
    # Preferisce il video 16:9 (youtu.be) che va live prima dello Short, sincronizzato con Threads (+15 min)
    for u in urls:
        if "youtu.be/" in u or "/watch" in u:
            return u
    return urls[0]


def _truncate_body(body: str, budget: int) -> str:
    """Taglia il corpo rispettando il budget, preferendo un confine di parola e senza superare i caratteri."""
    if budget <= 0:
        return ""
    if len(body) <= budget:
        return body
    if budget == 1:
        return "…"
    candidate = body[: budget - 1]
    space = candidate.rfind(" ")
    if space > 0 and space >= budget // 2:
        candidate = candidate[:space]
    candidate = candidate.rstrip()
    return f"{candidate}…" if candidate else "…"


def sanitize_social_copy(text: str, service: str, yt_url: str = "") -> str:
    """Applica guardrail SEO per piattaforma: rimuove hashtag spam, limita il numero di hashtag e rispetta i limiti caratteri.

    Il footer (link YouTube + hashtag) ha priorità sul corpo: su Threads il link viene
    sempre preservato e il testo può ridursi anche a un solo carattere/emoji.
    """
    svc = service.lower()
    max_tags = 1 if svc == "threads" else 5
    max_chars = 490 if svc == "threads" else 2100

    # Estrae tutti gli hashtag preservando l'ordine, filtrando quelli generici spam
    found_tags = re.findall(r"(?<!\S)#\w+", text)
    clean_tags = []
    seen = set()
    for tag in found_tags:
        low = tag.lower()
        if low in SPAM_HASHTAGS or low in seen:
            continue
        seen.add(low)
        clean_tags.append(tag)
        if len(clean_tags) >= max_tags:
            break

    # Pulisce il corpo dagli hashtag sparsi/eccessivi per accodare solo quelli mirati
    body = re.sub(r"(?<!\S)#\w+", "", text)

    # Protegge il link: se già presente nel corpo lo sposta nel footer per non troncarlo.
    link_part = ""
    if svc == "threads" and yt_url:
        # Rimuove solo il link esatto: evita di corrompere URL più lunghi che lo contengono.
        body = re.sub(rf"(?:▶️\s*)?(?<![\w/]){re.escape(yt_url)}(?![\w/])", "", body)
        link_part = f"▶️ {yt_url}"

    body = re.sub(r"[ \t]+", " ", body)
    body = re.sub(r"\n{3,}", "\n\n", body).strip()

    tag_part = " ".join(clean_tags)
    footer = "\n\n".join(part for part in (link_part, tag_part) if part)

    if footer:
        if len(footer) <= max_chars:
            budget = max_chars - len(footer) - 2
            body = _truncate_body(body, budget)
            return f"{body}\n\n{footer}" if body else footer
        # Footer oltre il limite: il link ha priorità sugli hashtag.
        if link_part and len(link_part) <= max_chars:
            tag_budget = max_chars - len(link_part) - 2
            if tag_part and tag_budget > 0:
                tag_part = tag_part[:tag_budget].rstrip()
                if tag_part:
                    return f"{link_part}\n\n{tag_part}"
            return link_part
        return footer[:max_chars].strip()

    return body[:max_chars].strip()


def load_social_copies(fallback_title: str, yt_url: str = "") -> dict[str, str]:
    """Legge i copy dedicati da *_social_pack.txt (con fallback compatibile con vecchi file)."""
    raw = ""
    for p in sorted(Path("output").glob("*_social_pack.txt")):
        raw = p.read_text(encoding="utf-8")
        break

    def _extract(header: str) -> str:
        m = re.search(rf"=== {re.escape(header)} ===\s*(.*?)(?=\n=== |\Z)", raw, re.DOTALL)
        return m.group(1).strip() if m else ""

    legacy = _extract("TIKTOK / REELS CAPTION")
    fallback = f"{fallback_title} — {ARTIST}. Ascoltala ora e dimmi cosa ne pensi! #aimusic #newmusic"

    tt_raw = _extract("TIKTOK CAPTION") or legacy or fallback
    ig_raw = _extract("INSTAGRAM REELS CAPTION") or legacy or fallback
    th_raw = _extract("THREADS POST") or legacy or f"Nuova uscita: {fallback_title} ({ARTIST}). Che voto le date da 1 a 10?"

    return {
        "tiktok": sanitize_social_copy(tt_raw, "tiktok"),
        "instagram": sanitize_social_copy(ig_raw, "instagram"),
        "threads": sanitize_social_copy(th_raw, "threads", yt_url=yt_url),
    }


_AUDIO_NOISE_WORDS = {
    "official", "audio", "video", "lyric", "lyrics", "visualizer",
    "version", "edit", "adattamento", "italiano", "italian", "full",
    "short", "18s", "9x16", "16x9", "remix", "testo",
}


def _norm_audio_text(text: str) -> str:
    clean = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", str(text or "").lower())
    clean = re.sub(r"[^a-z0-9àèéìòóù\s]", " ", clean)
    tokens = [t for t in clean.split() if t and t not in _AUDIO_NOISE_WORDS]
    return " ".join(tokens)


def select_confident_instagram_audio(
    tracks: list[dict],
    target_title: str,
    target_artist: str = "",
) -> dict | None:
    """
    Seleziona una traccia audio Instagram SOLO se il match e' ad alta confidenza:
    - titolo molto simile (>=0.88) + artista/creator coerente, OPPURE
    - match titolo quasi esatto (>=0.96) univoco senza conflitto di artista.
    Restituisce None se esiste qualsiasi ambiguita'.
    """
    from difflib import SequenceMatcher

    norm_t = _norm_audio_text(target_title)
    norm_a = _norm_audio_text(target_artist)
    if len(norm_t) < 3 or not tracks:
        return None

    t_tokens = set(norm_t.split())
    a_tokens = set(norm_a.split()) if norm_a else set()

    scored: list[tuple[float, bool, bool, dict]] = []
    for item in tracks:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        cand_t = _norm_audio_text(item.get("title", ""))
        if not cand_t:
            continue
        c_tokens = set(cand_t.split())
        seq_ratio = SequenceMatcher(None, norm_t, cand_t).ratio()
        overlap = len(t_tokens & c_tokens) / max(1, len(t_tokens | c_tokens))
        title_score = max(seq_ratio, overlap)

        cand_artist_raw = f"{item.get('displayArtist') or ''} {item.get('creatorUsername') or ''}"
        cand_a = _norm_audio_text(cand_artist_raw)
        artist_match = False
        artist_conflict = False
        if a_tokens and cand_a:
            ca_tokens = set(cand_a.split())
            if (a_tokens & ca_tokens) or (norm_a.replace(" ", "") in cand_a.replace(" ", "")):
                artist_match = True
            else:
                artist_conflict = True

        if (title_score >= 0.88 and artist_match) or (
            title_score >= 0.96 and not artist_conflict
        ):
            bonus = 0.08 if artist_match else 0.0
            scored.append((title_score + bonus, artist_match, artist_conflict, item))

    if not scored:
        return None
    scored.sort(key=lambda x: x[0], reverse=True)
    # Se ci sono due candidati diversi quasi a pari merito senza match artista, evita scelte incerte
    if len(scored) >= 2 and not scored[0][1] and (scored[0][0] - scored[1][0]) < 0.05:
        return None
    return scored[0][3]


def search_instagram_audio_catalog(channel_id: str, query: str) -> list[dict]:
    """Interroga Buffer GraphQL searchInstagramAudioCatalog (experimental, solo se supportato dal canale)."""
    if not BUFFER_API_TOKEN or not channel_id or not query.strip():
        return []
    if os.environ.get("TESTING") == "1" and os.environ.get("BUFFER_ALLOW_TEST_HTTP") != "1":
        return []
    gql = """
    query SearchIgAudio($input: SearchInstagramAudioCatalogInput!) {
      searchInstagramAudioCatalog(input: $input) {
        ... on InstagramAudioCatalogSuccess {
          audio {
            id
            title
            displayArtist
            creatorUsername
            type
            duration
          }
        }
      }
    }
    """
    try:
        data = buffer_graphql(gql, {"input": {"channelId": channel_id, "query": query.strip()[:80]}}, retries=1)
        payload = data.get("searchInstagramAudioCatalog") or {}
        audio_list = payload.get("audio") or []
        return audio_list if isinstance(audio_list, list) else []
    except Exception as exc:
        print(f"ℹ️ Ricerca audio Instagram non disponibile ({str(exc)[:110]}), uso audio del video.")
        return []


def find_confident_instagram_audio(channel_id: str, title: str, artist: str = "") -> dict | None:
    """Cerca l'audio di riferimento su Instagram e lo restituisce solo se il match e' certo."""
    if os.environ.get("BUFFER_IG_ATTACH_AUDIO", "1").strip().lower() in ("0", "false", "no"):
        return None
    queries = []
    if title and artist:
        queries.append(f"{title} {artist}")
    if title:
        queries.append(title)
    for q in queries:
        tracks = search_instagram_audio_catalog(channel_id, q)
        best = select_confident_instagram_audio(tracks, target_title=title, target_artist=artist)
        if best:
            return best
    return None


def create_buffer_post(channel_id: str, service: str, text: str, video_url: str = "", image_url: str = "", audio_id: str = "", due_at: str = "") -> dict:
    mutation = """
    mutation CreatePost($input: CreatePostInput!) {
      createPost(input: $input) {
        ... on PostActionSuccess {
          post {
            id
            status
          }
        }
        ... on MutationError {
          message
        }
      }
    }
    """
    post_input: dict = {
        "channelId": channel_id,
        "text": text,
        "schedulingType": "automatic",
        "mode": "customScheduled" if due_at else BUFFER_MODE,
    }
    if due_at:
        post_input["dueAt"] = due_at

    svc = service.lower()
    if svc in ("instagram", "tiktok") and video_url:
        post_input["assets"] = [{"video": {"url": video_url}}]
        if svc == "instagram":
            ig_meta: dict = {"type": "reel", "shouldShareToFeed": True}
            if audio_id:
                ig_meta["audio"] = {"audioId": audio_id}
            post_input["metadata"] = {"instagram": ig_meta}
    elif svc == "threads" and image_url:
        post_input["assets"] = [{"image": {"url": image_url}}]

    import copy
    _svc_low = str(service or "").lower()
    if audio_id and _svc_low == "instagram":
        _ig_meta = post_input.setdefault("metadata", {}).setdefault(
            "instagram", {"type": "reel", "shouldShareToFeed": True}
        )
        _ig_meta["audio"] = {"audioId": audio_id}
    try:
        res = buffer_graphql(mutation, {"input": copy.deepcopy(post_input)})
        out = res.get("createPost", {})
        if audio_id and out.get("message") and _svc_low == "instagram":
            fb_input = copy.deepcopy(post_input)
            fb_input.get("metadata", {}).get("instagram", {}).pop("audio", None)
            res = buffer_graphql(mutation, {"input": fb_input})
            out = res.get("createPost", {})
        return out
    except Exception as exc:
        if audio_id and _svc_low == "instagram":
            print(f"ℹ️ Audio Instagram rifiutato ({str(exc)[:100]}), ripubblico Reel con audio del video.")
            fb_input = copy.deepcopy(post_input)
            fb_input.get("metadata", {}).get("instagram", {}).pop("audio", None)
            res = buffer_graphql(mutation, {"input": fb_input})
            return res.get("createPost", {})
        raise


def main():
    is_channel_b = channels.is_b(ARTIST)
    active_token = BUFFER_TOKEN_B if is_channel_b else BUFFER_TOKEN_A
    if not active_token:
        missing = "BUFFER_API_TOKEN_CHANNEL_B" if is_channel_b else "BUFFER_API_TOKEN"
        print(f"⚠️ {missing} non configurato per {ARTIST}, salto pubblicazione su Buffer.")
        return

    with use_buffer_token(active_token):

        buffer_channels = get_buffer_channels()
        target_services = {"instagram", "threads", "tiktok"}
        selected = [c for c in buffer_channels if str(c.get("service", "")).lower() in target_services]
        if not selected:
            print("⚠️ Nessun canale Instagram/Threads/TikTok trovato su Buffer.")
            return

        files = get_drive_files(FOLDER_NAME)
        short_file = find_drive_file(files, ("short_18s", "tiktok", "9x16"), (".mp4", ".mov"))
        clip_b_file = find_drive_file(files, ("short_clipb", "clipb_18s"), (".mp4", ".mov"), allow_fallback=False)
        if clip_b_file and short_file and clip_b_file.get("ID") == short_file.get("ID"):
            clip_b_file = None
        cover_file = find_drive_file(files, ("cover", "thumb_9x16"), (".jpg", ".jpeg", ".png"))

        video_url = drive_direct_url(FOLDER_NAME, short_file) if short_file else ""
        clip_b_url = drive_direct_url(FOLDER_NAME, clip_b_file) if clip_b_file else ""
        image_url = drive_direct_url(FOLDER_NAME, cover_file) if cover_file else ""
        yt_url = get_youtube_url()

        title = SONG_NAME.replace("_", " ").strip().title() if SONG_NAME else FOLDER_NAME
        copies = load_social_copies(title, yt_url=yt_url)

        # Legge l'orario di pubblicazione YouTube per sincronizzare Threads/social (zero link a video privati)
        sched_info = {}
        sched_path = Path("output/schedule_info.json")
        if sched_path.is_file():
            try:
                sched_info = json.loads(sched_path.read_text(encoding="utf-8"))
            except Exception:
                sched_info = {}
        market = sched_info.get("market") or os.environ.get("MARKET", "Italian")
        yt_pub_dt = None
        if sched_info.get("youtube_publish_at"):
            try:
                yt_pub_dt = datetime.fromisoformat(sched_info["youtube_publish_at"].replace("Z", "+00:00"))
            except ValueError:
                yt_pub_dt = None

        outcomes = []
        for ch in selected:
            svc = str(ch.get("service", "")).lower()
            ch_id = ch["id"]
            ch_name = ch.get("name", svc)

            if svc in ("instagram", "tiktok") and not video_url:
                print(f"⚠️ Nessun video verticale trovato su Drive per {svc}, salto.")
                outcomes.append(f"⚠️ {svc} (no video)")
                continue

            booked_ch = get_buffer_scheduled_datetimes(ch.get("organizationId", ""), ch_id)
            if booked_ch:
                print(f"-> Backlog Buffer ({svc}): {len(booked_ch)} post gia programmati.")
            not_before = (yt_pub_dt + timedelta(minutes=15)) if (svc == "threads" and yt_pub_dt) else yt_pub_dt
            due_utc, due_lbl = smart_scheduler.compute_best_schedule(
                svc,
                artist=ARTIST,
                market=market,
                not_before_utc=not_before,
                booked_datetimes_utc=booked_ch,
            )
            text = copies.get(svc, copies["tiktok"])
            ig_audio_id = ""
            if svc == "instagram" and video_url:
                matched_audio = find_confident_instagram_audio(ch_id, title, ARTIST)
                if matched_audio:
                    ig_audio_id = str(matched_audio.get("id") or "")
                    print(f"🎵 Audio Instagram agganciato con certezza: {matched_audio.get('title')} ({matched_audio.get('displayArtist') or matched_audio.get('creatorUsername')})")
            result = create_buffer_post(ch_id, svc, text, video_url=video_url, image_url=image_url, audio_id=ig_audio_id, due_at=due_utc)
            if result.get("message"):
                print(f"❌ Buffer ({svc} - {ch_name}): {result['message']}")
                outcomes.append(f"❌ {svc}")
            else:
                post_id = result.get("post", {}).get("id", "ok")
                print(f"✅ Buffer ({svc} - {ch_name}): programmato per {due_lbl} ({post_id})")
                outcomes.append(f"✅ {svc} ({due_lbl})")

                # 2a Clip 9:16 (Clip B) distanziata di +4 giorni su Instagram Reels & TikTok
                if clip_b_url and svc in ("instagram", "tiktok"):
                    try:
                        clip_a_dt = smart_scheduler.parse_utc_iso(due_utc) or datetime.now(timezone.utc)
                        cb_due_utc, cb_due_lbl = smart_scheduler.compute_best_schedule(
                            svc,
                            artist=ARTIST,
                            market=market,
                            not_before_utc=clip_a_dt + timedelta(days=4),
                            booked_datetimes_utc=[clip_a_dt],
                            min_gap_hours=24.0,
                            search_days=30,
                        )
                        cb_text = build_clip_b_copy(text, svc, title, ARTIST)
                        cb_res = create_buffer_post(ch_id, svc, cb_text, video_url=clip_b_url, due_at=cb_due_utc)
                        if cb_res.get("message"):
                            print(f"[!] Buffer Clip B ({svc}): {cb_res['message']}")
                        else:
                            print(f"✅ Buffer Clip B ({svc} - {ch_name}): programmata per {cb_due_lbl}")
                            outcomes.append(f"✅ {svc} Pt.2 ({cb_due_lbl})")
                    except Exception as cb_buf_err:
                        print(f"[!] Errore programmazione Clip B su Buffer ({svc}): {cb_buf_err}")

        if outcomes and TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
            summary = f"📣 Buffer ({ARTIST} — Smart Schedule): " + " | ".join(outcomes)
            try:
                requests.post(
                    f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                    json={"chat_id": TELEGRAM_CHAT_ID, "text": summary},
                    timeout=10,
                )
            except Exception as e:
                print(f"⚠️ Errore notifica Telegram Buffer: {e}")


if __name__ == "__main__":
    main()
