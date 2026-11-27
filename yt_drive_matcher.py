import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from googleapiclient.http import MediaFileUpload

from core_utils import LANG_NAME_TO_CODE as _LONG_LANG_HINTS
from core_utils import SHORT_LANG_CODES as _SHORT_LANG_CODES

# Nomi estesi (>=4 lettere) sicuri da cercare ovunque nel nome file.
_LANG_NAME_HINTS = {k: v for k, v in _LONG_LANG_HINTS.items() if len(k) > 3}
# Codici ISO a tre lettere: ambigui (es. "por", "ces"), li accettiamo solo in coda o tra parentesi.
_LANG_CODE3_HINTS = {k: v for k, v in _LONG_LANG_HINTS.items() if len(k) == 3}

DEFAULT_DRIVE_FOLDER_IDS = (
    "1etgHCWxXUyJ5tt1dcjZyt9kHHTxvwswj",
    "1Vp7z9GCnsh3LhTSVUs3C6CCu5H4FCey-",
)

_STOP_WORDS = {
    "official", "video", "audio", "visualizer", "lyric", "lyrics", "shorts",
    "short", "music", "song", "version", "versione", "adattamento", "testo",
    "remix", "edit", "ai", "spim", "project", "itphonk", "full", "hd", "4k",
}

_SRT_TRAILING_NOISE = {
    "srt", "lyrics", "lyric", "sub", "subs", "subtitle", "subtitles",
    "caption", "captions", "cc", "final", "official", "clean", "sync",
}

_SKIP_TEXT_PATTERNS = ("enhance_report", "image_prompt", "schedule_info", "youtube_links")
_FOLDER_ASSETS_CACHE: dict[tuple[str, str], tuple[list[dict], str, list[str]]] = {}


def clear_drive_cache() -> None:
    _FOLDER_ASSETS_CACHE.clear()


def get_audit_drive_folder_ids() -> list[str]:
    raw = os.environ.get("YT_AUDIT_DRIVE_FOLDERS", "").strip()
    if raw:
        return [x.strip() for x in raw.split(",") if x.strip()]
    return list(DEFAULT_DRIVE_FOLDER_IDS)


def _normalize_text(text: str) -> str:
    s = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"^\d{4}-\d{2}-\d{2}_\d{4}_", "", s.strip())
    s = re.sub(r"[^a-z0-9]+", " ", s.lower())
    return " ".join(s.split())


def _significant_tokens(text: str) -> set[str]:
    norm = _normalize_text(text)
    toks = [t for t in norm.split() if len(t) >= 2 and t not in _STOP_WORDS]
    return set(toks) if toks else set(norm.split())


def _rclone_lsjson(folder_id: str, subpath: str = "", dirs_only: bool = False, files_only: bool = False) -> list[dict]:
    if not shutil.which("rclone"):
        return []
    remote = f"gdrive:{subpath}" if subpath else "gdrive:"
    cmd = ["rclone", "lsjson", remote, "--drive-root-folder-id", folder_id]
    if dirs_only:
        cmd.append("--dirs-only")
    elif files_only:
        cmd.append("--files-only")
    try:
        raw = subprocess.check_output(cmd, text=True, stderr=subprocess.PIPE, timeout=30)
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except Exception as e:
        print(f"[DriveAudit] rclone lsjson saltato ({folder_id}/{subpath}): {e}")
        return []


def _rclone_cat(folder_id: str, subpath: str) -> str:
    if not shutil.which("rclone"):
        return ""
    cmd = ["rclone", "cat", f"gdrive:{subpath}", "--drive-root-folder-id", folder_id]
    try:
        return subprocess.check_output(cmd, text=True, stderr=subprocess.PIPE, timeout=30)
    except Exception as e:
        print(f"[DriveAudit] rclone cat fallito ({subpath}): {e}")
        return ""


def index_drive_folders(folder_ids: list[str] | None = None) -> list[dict]:
    """Indicizza le sottocartelle presenti nelle cartelle Drive di audit."""
    ids = folder_ids if folder_ids is not None else get_audit_drive_folder_ids()
    indexed = []
    for root_id in ids:
        dirs = _rclone_lsjson(root_id, dirs_only=True)
        for d in dirs:
            name = str(d.get("Name") or "").strip()
            if not name or name.lower() == "promo_cards":
                continue
            indexed.append({
                "root_folder_id": root_id,
                "folder_name": name,
                "norm_name": _normalize_text(name),
                "tokens": _significant_tokens(name),
            })
    return indexed


def match_video_to_drive_folder(video_title: str, indexed_folders: list[dict]) -> dict | None:
    """Abbina un titolo YouTube alla sottocartella Drive piu pertinente evitando falsi positivi."""
    v_norm = _normalize_text(video_title)
    v_tokens = _significant_tokens(video_title)
    if not v_tokens or not indexed_folders:
        return None

    best = None
    best_score = 0.0

    for folder in indexed_folders:
        f_norm = folder.get("norm_name") or _normalize_text(folder.get("folder_name", ""))
        f_tokens = folder.get("tokens") or _significant_tokens(folder.get("folder_name", ""))
        if not f_tokens:
            continue

        inter = v_tokens & f_tokens
        if not inter:
            continue

        coverage_f = len(inter) / len(f_tokens)
        coverage_v = len(inter) / len(v_tokens)
        score = (0.65 * coverage_f) + (0.35 * coverage_v)

        if f_norm and len(f_norm) >= 5 and f_norm in v_norm:
            score += 0.30
        elif v_norm and len(v_norm) >= 5 and v_norm in f_norm:
            score += 0.20

        if len(inter) == 1 and len(f_tokens) > 1 and score < 0.75:
            continue

        if score > best_score:
            best_score = score
            best = folder

    return best if best_score >= 0.55 else None


def detect_srt_language(filename: str, fallback_lang: str = "it") -> str:
    """Deduce la lingua del file .srt evitando falsi positivi su parole di 2 lettere nel titolo."""
    raw = str(filename or "").strip()
    stem = re.sub(r"\.srt$", "", raw, flags=re.IGNORECASE)
    # Rende il matching insensibile agli accenti (es. "ceština"/"français").
    stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")

    # 1) Tag esplicito tra parentesi/quadre es. (it) o [cs]
    for m in re.findall(r"[(\[]([a-zA-Z]{2,12})[)\]]", stem):
        low = m.lower()
        if low in _LONG_LANG_HINTS:
            return _LONG_LANG_HINTS[low]
        if low in _SHORT_LANG_CODES:
            return _SHORT_LANG_CODES[low]

    tokens = re.findall(r"[a-z]+", stem.lower())
    # 2) Nomi estesi di lingua ovunque nel nome file (es. italian, ceco, portuguese)
    for tok in tokens:
        if tok in _LANG_NAME_HINTS:
            return _LANG_NAME_HINTS[tok]

    # 3) Codici ISO a 2/3 lettere solo in coda (dopo rimozione suffissi tipo _lyrics/_subs)
    trimmed = list(tokens)
    while trimmed and (trimmed[-1] in _SRT_TRAILING_NOISE or re.fullmatch(r"v\d+", trimmed[-1])):
        trimmed.pop()
    if trimmed and trimmed[-1] in _SHORT_LANG_CODES:
        return _SHORT_LANG_CODES[trimmed[-1]]
    if trimmed and trimmed[-1] in _LANG_CODE3_HINTS:
        return _LANG_CODE3_HINTS[trimmed[-1]]

    # Normalizza il fallback (es. "Italian", "en-US", "it_IT") in un codice ISO valido.
    for tok in re.findall(r"[a-z]+", str(fallback_lang or "it").strip().lower()):
        if tok in _LONG_LANG_HINTS:
            return _LONG_LANG_HINTS[tok]
        if tok in _SHORT_LANG_CODES:
            return _SHORT_LANG_CODES[tok]
    return "it"


def list_existing_caption_languages(youtube_service, video_id: str) -> set[str]:
    """Restituisce i codici lingua dei sottotitoli manuali gia allegati al video YouTube."""
    if not youtube_service or not video_id:
        return set()
    try:
        resp = youtube_service.captions().list(part="snippet", videoId=video_id).execute()
        langs = set()
        for item in resp.get("items", []):
            snip = item.get("snippet") or {}
            if str(snip.get("trackKind") or "").lower() == "asr":
                continue
            lang = str(snip.get("language") or "").strip().lower()
            if lang:
                langs.add(lang.split("-")[0])
        return langs
    except Exception as e:
        print(f"[DriveAudit] Lettura sottotitoli esistenti per {video_id} saltata: {e}")
        return set()


def _extract_relevant_drive_text(root_folder_id: str, folder_name: str, files: list[dict], max_chars: int = 1500) -> tuple[str, list[str]]:
    """Legge in modo compatto i file testuali utili (SEO pack, social pack, lyrics, composition) per il prompt SEO."""
    def _priority(fname: str) -> int:
        low = fname.lower()
        if any(skip in low for skip in _SKIP_TEXT_PATTERNS):
            return 99
        if "seo_pack" in low or "seo" in low:
            return 1
        if "social_pack" in low:
            return 2
        if "lyrics" in low:
            return 3
        if "gemini_composition" in low:
            return 4
        return 10

    txt_files = [
        f for f in files
        if str(f.get("Name") or "").lower().endswith((".txt", ".md"))
        and _priority(str(f.get("Name") or "")) < 99
    ]
    txt_files.sort(key=lambda f: (_priority(str(f.get("Name") or "")), str(f.get("Name") or "").lower()))

    chunks = []
    used_names = []
    used_len = 0

    for f in txt_files[:2]:
        fname = str(f.get("Name") or "")
        content = _rclone_cat(root_folder_id, f"{folder_name}/{fname}").strip()
        if not content:
            continue
        content = re.sub(r"\n{3,}", "\n\n", content)
        remaining = max_chars - used_len
        if remaining < 120:
            break
        snippet = content[: min(remaining, 800)].strip()
        chunks.append(f"--- {fname} ---\n{snippet}")
        used_names.append(fname)
        used_len += len(snippet) + len(fname) + 12

    return "\n\n".join(chunks), used_names


def inspect_video_drive_assets(video: dict, indexed_folders: list[dict], youtube_service=None) -> dict | None:
    """Cerca la cartella Drive del video, individua eventuali .srt mancanti su YouTube ed estrae il contesto SEO."""
    matched = match_video_to_drive_folder(video.get("title", ""), indexed_folders)
    if not matched:
        return None

    root_id = matched["root_folder_id"]
    folder_name = matched["folder_name"]
    cache_key = (root_id, folder_name)
    if cache_key in _FOLDER_ASSETS_CACHE:
        files, text_context, used_files = _FOLDER_ASSETS_CACHE[cache_key]
    else:
        files = _rclone_lsjson(root_id, subpath=folder_name, files_only=True)
        if not files:
            return None
        text_context, used_files = _extract_relevant_drive_text(root_id, folder_name, files)
        _FOLDER_ASSETS_CACHE[cache_key] = (files, text_context, used_files)

    fallback_lang = video.get("default_audio_language") or video.get("default_language") or "it"
    srt_files = []
    for f in files:
        fname = str(f.get("Name") or "")
        if fname.lower().endswith(".srt"):
            srt_files.append({
                "root_folder_id": root_id,
                "folder_name": folder_name,
                "file_name": fname,
                "language": detect_srt_language(fname, fallback_lang=fallback_lang),
            })

    existing_langs = list_existing_caption_languages(youtube_service, video.get("video_id", "")) if srt_files else set()
    missing_srt = [s for s in srt_files if s["language"].split("-")[0] not in existing_langs]

    return {
        "root_folder_id": root_id,
        "folder_name": folder_name,
        "srt_files": srt_files,
        "missing_srt": missing_srt,
        "used_files": used_files,
        "text_context": text_context,
    }


def upload_missing_srts_to_youtube(youtube_service, video_id: str, missing_srt: list[dict]) -> tuple[list[str], list[str]]:
    """Scarica da Drive i file .srt mancanti e li carica sul video YouTube come sottotitoli."""
    uploaded_langs = []
    warnings = []
    existing_langs = list_existing_caption_languages(youtube_service, video_id)

    for item in missing_srt or []:
        lang = str(item.get("language") or "it").strip().lower()
        base_lang = lang.split("-")[0]
        if base_lang in existing_langs:
            continue

        root_id = item.get("root_folder_id", "")
        folder_name = item.get("folder_name", "")
        file_name = item.get("file_name", "")
        if not all([root_id, folder_name, file_name]):
            continue

        srt_content = _rclone_cat(root_id, f"{folder_name}/{file_name}")
        if not srt_content.strip():
            warnings.append(f"{file_name}: vuoto o illeggibile")
            continue

        tmp_path = ""
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".srt", delete=False, encoding="utf-8") as tf:
                tf.write(srt_content)
                tmp_path = tf.name

            media = MediaFileUpload(tmp_path, mimetype="application/octet-stream", resumable=False)
            youtube_service.captions().insert(
                part="snippet",
                body={
                    "snippet": {
                        "videoId": video_id,
                        "language": base_lang,
                        "name": f"Lyrics ({base_lang.upper()})",
                        "isDraft": False,
                    }
                },
                media_body=media,
            ).execute()
            uploaded_langs.append(base_lang)
            existing_langs.add(base_lang)
            print(f"-> Sottotitoli SRT ({base_lang}) allegati a {video_id}: {file_name}")
        except Exception as e:
            err_s = str(e)
            if "403" in err_s or "insufficient" in err_s.lower() or "forbidden" in err_s.lower():
                warnings.append(f"SRT {base_lang}: permessi insufficienti (serve scope youtube.force-ssl)")
            else:
                warnings.append(f"SRT {base_lang}: {err_s[:100]}")
            print(f"[!] Errore upload SRT {file_name} su {video_id}: {e}")
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.remove(tmp_path)

    return uploaded_langs, warnings


def format_drive_seo_prompt_block(drive_context: dict | None) -> str:
    if not drive_context:
        return ""
    parts = []
    if drive_context.get("text_context"):
        parts.append(
            f"\n\nFILE DRIVE ({drive_context.get('folder_name', '')}):\n"
            f"{drive_context['text_context']}\n"
            "ISTRUZIONE DRIVE: Integra nella SEO solo cio che aggiunge valore (credits originale, disclaimer AI, lyrics puliti, BPM/genere, tag utili); ignora note mastering/prompt immagini."
        )
    if drive_context.get("missing_srt"):
        names = ", ".join(f"{s['file_name']} [{s['language']}]" for s in drive_context["missing_srt"])
        parts.append(f"\nSRT PRONTI DA ALLEGARE: {names}.")
    return "".join(parts)
