"""
Pipeline autonoma per la creazione di canzoni tradotte (es. italiano su spim ai project):
1) Analisi stile originale + traduzione cantabile metrica (OpenRouter Free -> OpenCode Free/Go -> Gemini)
2) Cover 3000x3000 ispirata alla canzone originale (OpenRouter Free quality-checked -> Gemini)
3) Generazione audio/canzone cantata nello stile originale (check OpenRouter Free -> Gemini Lyria)
   + mastering adattivo Python (`adaptive_master.py` se presente)
4) Video promozionali Music Visualizer 16:9 + 9:16 con testo sincronizzato e .srt (`lyric_visualizer.py`)
5) Tracking qualita' + memoria di miglioramento continuo (`translation_quality_history.json`)
"""
from __future__ import annotations

import io
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageStat

import ai_quality_tracker
import free_ai_router
import lyric_visualizer
from core_utils import atomic_write_json, load_json_safe
from usage_tracker import RunUsageTracker

try:
    import ai_config
except ImportError:
    ai_config = None

try:
    from google import genai
    from google.genai import types as genai_types
except ImportError:
    genai = None
    genai_types = None

OUTPUT_DIR = "output"
TRANSLATION_HISTORY_FILE = "translation_quality_history.json"
OPENCODE_GO_BASE_URL = "https://opencode.ai/zen/go/v1"
OPENCODE_GO_CHEAP_MODELS = ("glm-5.3-flash", "qwen3.8-flash", "mimo-v2.5-pro")

TEXT_MODEL = getattr(ai_config, "TEXT_MODEL", "gemini-3.8-flash") if ai_config else "gemini-3.8-flash"
IMAGE_MODEL = getattr(ai_config, "IMAGE_MODEL", "gemini-3.1-flash-lite-image") if ai_config else "gemini-3.1-flash-lite-image"
MUSIC_MODEL = getattr(ai_config, "MUSIC_MODEL", "lyria-3.5") if ai_config else "lyria-3.5"


def _slugify(title: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9_\s-]", "", str(title or "translated_song").strip())
    slug = re.sub(r"[\s-]+", "_", clean).strip("_").lower()
    return slug[:64] or "translated_song"


def load_translation_history(path: str | Path = TRANSLATION_HISTORY_FILE) -> dict[str, Any]:
    data = load_json_safe(str(path), {})
    if not isinstance(data, dict):
        return {"runs": [], "lessons": []}
    data.setdefault("runs", [])
    data.setdefault("lessons", [])
    return data


def build_translation_improvement_hints(
    history_path: str | Path = TRANSLATION_HISTORY_FILE,
) -> str:
    """Estrae lezioni concrete dai run precedenti per migliorare testi, cover e sync ad ogni run."""
    data = load_translation_history(history_path)
    runs = data.get("runs") or []
    if not runs:
        return ""

    hints: list[str] = []
    recent = runs[-6:]
    long_line_fails = sum(1 for r in recent if "lines_too_long_for_overlay" in (r.get("issues") or []))
    low_cov_fails = sum(1 for r in recent if "low_lyric_count" in (r.get("issues") or []))
    cover_fails = sum(1 for r in recent if "cover_low_contrast" in (r.get("issues") or []))
    audio_short = sum(1 for r in recent if "audio_too_short" in (r.get("issues") or []))

    if long_line_fails >= 1:
        hints.append(
            "- Mantieni OGNI verso cantato entro max 42 caratteri (6-8 parole) cosi' il testo in "
            "sovraimpressione resta sempre nitido e leggibile sul video 9:16."
        )
    if low_cov_fails >= 1:
        hints.append(
            "- Scrivi un testo completo di almeno 18-24 versi distribuiti in [Intro], [Verse 1], "
            "[Chorus], [Verse 2], [Bridge], [Chorus], [Outro] per coprire tutta la durata del brano."
        )
    if cover_fails >= 1:
        hints.append(
            "- Nel cover_art_prompt enfatizza contrasto cromatico forte, soggetto centrale iconico "
            "e colori vividi che risaltino dietro le barre del music visualizer."
        )
    if audio_short >= 1:
        hints.append(
            "- Specifica chiaramente struttura completa 2:00-2:40 min con transizioni chiare tra strofa e ritornello."
        )

    best_runs = sorted(
        [r for r in runs if float(r.get("overall_score") or 0) >= 82.0],
        key=lambda r: float(r.get("overall_score") or 0),
        reverse=True,
    )[:2]
    if best_runs:
        models_ok = ", ".join(sorted({str(r.get("text_model") or "") for r in best_runs if r.get("text_model")}))
        if models_ok:
            hints.append(f"- Benchmark storici ad alta qualita' (modelli top: {models_ok}): mantieni ritmo fedele e rime naturali.")

    return "\n".join(hints)


def evaluate_translation_run(
    *,
    lyrics_text: str,
    image_path: str | None,
    audio_duration_s: float,
    lyric_coverage: float,
) -> tuple[float, list[str]]:
    """Valuta oggettivamente (0..100, 0 token AI) la qualita' complessiva del run per migliorarsi."""
    score = 50.0
    issues: list[str] = []

    parsed = lyric_visualizer.parse_lyrics_lines(lyrics_text)
    if len(parsed) >= 14:
        score += 18.0
    elif len(parsed) >= 8:
        score += 10.0
    else:
        score -= 12.0
        issues.append("low_lyric_count")

    if parsed:
        avg_len = sum(len(x["text"]) for x in parsed) / len(parsed)
        if avg_len <= 48:
            score += 8.0
        else:
            score -= 6.0
            issues.append("lines_too_long_for_overlay")

    if image_path and os.path.exists(image_path):
        try:
            img = Image.open(image_path).convert("RGB")
            w, h = img.size
            std = max(ImageStat.Stat(img).stddev)
            if w >= 1024 and h >= 1024 and std >= 18.0:
                score += 12.0
            else:
                issues.append("cover_low_contrast")
        except Exception:
            issues.append("cover_unreadable")
    else:
        score -= 15.0
        issues.append("missing_cover")

    if audio_duration_s >= 60.0:
        score += 10.0
    elif audio_duration_s >= 20.0:
        score += 5.0
    else:
        score -= 12.0
        issues.append("audio_too_short")

    if lyric_coverage >= 0.55:
        score += 6.0
    elif lyric_coverage > 0:
        score += 2.0

    return round(max(0.0, min(100.0, score)), 1), issues


def persist_translation_run(
    record: dict[str, Any],
    history_path: str | Path = TRANSLATION_HISTORY_FILE,
) -> dict[str, Any]:
    if os.environ.get("TESTING") == "1" and str(history_path) == TRANSLATION_HISTORY_FILE:
        return record
    data = load_translation_history(history_path)
    runs = list(data.get("runs") or [])
    runs.append(record)
    data["runs"] = runs[-80:]
    data["updated_at"] = datetime.now(timezone.utc).isoformat()
    atomic_write_json(str(history_path), data)
    return record


def _try_opencode_go_cheap_text(
    *,
    prompt: str,
    system_instruction: str,
    wants_json: bool = True,
) -> tuple[Any | None, str]:
    """Tentativo intermedio su OpenCode Go/economico se i modelli OpenRouter/OpenCode Free falliscono."""
    oc_key = os.environ.get("OPENCODE_API_KEY", "").strip()
    if not oc_key or os.environ.get("TESTING") == "1":
        return None, ""
    if os.environ.get("OPENCODE_USE_GO", "1").strip().lower() in ("0", "false", "no"):
        return None, ""

    cfg = {
        "system_instruction": system_instruction,
        "response_mime_type": "application/json" if wants_json else "text/plain",
        "temperature": 0.25,
    }
    for model_id in OPENCODE_GO_CHEAP_MODELS:
        try:
            resp = free_ai_router._call_openai_compatible(
                provider_name="opencode_free",
                base_url=OPENCODE_GO_BASE_URL,
                api_key=oc_key,
                model_id=model_id,
                user_content=prompt,
                config=cfg,
                task_kind="song_translation",
            )
            used = f"opencode-go/{model_id}"
            resp.model_used = used
            print(f"🟣 [Translation Router] Completato via OpenCode Go ({used})")
            return resp, used
        except Exception as exc:
            print(f"⚠️ [Translation Router] OpenCode Go {model_id} fallito: {str(exc)[:110]}")
    return None, ""


def _generate_text_with_policy(
    client,
    *,
    prompt: str,
    system_instruction: str,
    wants_json: bool = True,
) -> tuple[Any, str]:
    """
    Policy per traduzione e prompt design:
      1) OpenRouter Free
      2) OpenCode Zen Free
      3) OpenCode Go / Economico (se disponibile)
      4) Gemini API fallback
    """
    cfg = {
        "system_instruction": system_instruction,
        "response_mime_type": "application/json" if wants_json else "text/plain",
        "temperature": 0.35 if not wants_json else 0.2,
    }

    def _gemini_or_go():
        go_resp, go_used = _try_opencode_go_cheap_text(
            prompt=prompt, system_instruction=system_instruction, wants_json=wants_json
        )
        if go_resp is not None:
            return go_resp, go_used
        if client is None:
            raise RuntimeError("Nessun provider AI disponibile (manca GOOGLE_API_KEY per fallback Gemini).")
        if ai_config is not None:
            return ai_config._gemini_generate_with_fallback(
                client, TEXT_MODEL, prompt, config=cfg, task_kind="song_translation"
            )
        r = client.models.generate_content(model=TEXT_MODEL, contents=prompt, config=cfg)
        return r, TEXT_MODEL

    return free_ai_router.generate_with_free_cascade(
        _gemini_or_go,
        model=TEXT_MODEL,
        contents=prompt,
        config=cfg,
        task_kind="song_translation",
        prefer_free=True,
    )


def phase_1_adapt_song_translation(
    client,
    *,
    title: str,
    original_prompt: str,
    genre: str,
    market: str,
    summary: str,
    usage: RunUsageTracker,
    history_path: str | Path = TRANSLATION_HISTORY_FILE,
) -> dict[str, Any]:
    """Analizza lo stile dell'originale e produce traduzione cantabile + spec Lyria + prompt cover."""
    hints = build_translation_improvement_hints(history_path)
    hints_block = f"\nMIGLIORAMENTI APPRESI DAI RUN PRECEDENTI:\n{hints}\n" if hints else ""

    system_instr = (
        "Sei un Elite Music Producer, Adattatore Metrico e Art Director per il canale YouTube 'spim ai project'. "
        "Devi creare un adattamento cantabile della canzone nella lingua target mantenendo fedelmente lo stile "
        "musicale, il BPM, l'energia vocale, la struttura e le rime dell'originale. "
        "Rispondi ESCLUSIVAMENTE con un oggetto JSON valido."
    )
    prompt = f"""
Crea il pacchetto completo per la traduzione/adattamento autonomo di questa canzone virale:
- Titolo SEO target: {title}
- Lingua/Mercato target: {market}
- Genere/Stile di riferimento: {genre}
- Contesto/Note originali: {summary}
- Prompt musicale originale: {original_prompt}
{hints_block}
Requisiti obbligatori:
1. Mantieni fedelmente lo STILE MUSICALE dell'originale (BPM, groove, timbro vocale, drop/ritornello, strumentazione).
2. Scrivi un testo cantabile in lingua `{market}` (20-28 versi brevi, <= 42 caratteri per riga per ottima leggibilita' nel music visualizer) strutturato con tag [Intro], [Verse 1], [Chorus], [Verse 2], [Bridge], [Chorus], [Outro].
3. Crea un `cover_art_prompt` in inglese per una copertina 1:1 3000x3000px ISPIRATA all'estetica, palette colori e vibe della canzone originale, ultra-moderna, ad alto contrasto, con "no text inside the image, 3000x3000px resolution".
4. Crea metadati YouTube SEO (`yt_title`, `yt_description`, `yt_tags`).

Restituisci SOLO JSON con queste chiavi esatte:
{{
  "display_title": "Titolo pulito mostrato sul video (max 48 char)",
  "original_style_notes": "Analisi sintetica dello stile, BPM, vocal e palette dell'originale",
  "music_specifications": "Descrizione musicale dettagliata in inglese per Lyria Audio (BPM, strumenti, voce, arrangiamento fedele all'originale)",
  "lyrics_arrangement": "Testo completo cantabile in {market} con sezioni [Intro], [Verse 1], [Chorus], ...",
  "cover_art_prompt": "Prompt dettagliato in inglese ispirato alla canzone originale, no text inside the image, 3000x3000px resolution",
  "yt_title": "Titolo SEO YouTube max 95 char",
  "yt_description": "Descrizione YouTube in {market} con disclosure AI",
  "yt_tags": ["tag1", "tag2", "tag3"]
}}
"""
    resp, used_model = _generate_text_with_policy(
        client, prompt=prompt, system_instruction=system_instr, wants_json=True
    )
    usage.record_response(used_model, resp, extra_kind="text")

    raw_json = free_ai_router._extract_json_string(getattr(resp, "text", "") or "{}")
    data = json.loads(raw_json)
    if not isinstance(data, dict):
        raise ValueError("Phase 1 translation non ha restituito un oggetto JSON.")
    data["text_model_used"] = used_model
    data["slug"] = _slugify(data.get("display_title") or title)
    return data


def phase_2_generate_inspired_cover(
    client,
    *,
    cover_prompt: str,
    song_slug: str,
    destination_folder: str | Path,
    usage: RunUsageTracker,
) -> tuple[str | None, str]:
    """Verifica OpenRouter Free (con quality gate) prima di passare a Gemini per la cover 3000x3000."""
    dest = Path(destination_folder)
    dest.mkdir(parents=True, exist_ok=True)
    prompt_text = f"Generate a vivid square 1:1 album cover art matching this description: {cover_prompt}"

    def _gemini_img():
        if client is None:
            raise RuntimeError("GOOGLE_API_KEY mancante per generazione cover Gemini.")
        cfg = (
            genai_types.GenerateContentConfig(response_modalities=["IMAGE"])
            if genai_types is not None
            else {"response_modalities": ["IMAGE"]}
        )
        r = client.models.generate_content(model=IMAGE_MODEL, contents=prompt_text, config=cfg)
        return r, IMAGE_MODEL

    resp, used_model = free_ai_router.generate_with_free_cascade(
        _gemini_img,
        model=IMAGE_MODEL,
        contents=prompt_text,
        config={"response_modalities": ["IMAGE"]},
        task_kind="image_gen",
        prefer_free=True,
    )
    usage.record_response(used_model, resp, extra_kind="image")

    image_bytes = None
    cands = getattr(resp, "candidates", None) or []
    if cands:
        parts = getattr(getattr(cands[0], "content", None), "parts", None) or []
        for part in parts:
            inline = getattr(part, "inline_data", None)
            if inline and getattr(inline, "data", None):
                image_bytes = bytes(inline.data)
                break

    if not image_bytes:
        return None, used_model

    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    if img.size != (3000, 3000):
        img = img.resize((3000, 3000), Image.Resampling.LANCZOS)
    out_cover = dest / f"{song_slug}_cover.jpg"
    img.save(out_cover, "JPEG", quality=95)
    print(f"🎨 Cover ispirata all'originale salvata: {out_cover} ({used_model})")
    return str(out_cover), used_model


def phase_3_generate_translated_audio(
    client,
    *,
    song_data: dict[str, Any],
    genre: str,
    destination_folder: str | Path,
    usage: RunUsageTracker,
) -> tuple[str | None, str]:
    """
    Verifica dinamicamente se esiste un modello musicale free di qualita' su OpenRouter;
    in assenza, genera la traccia cantata nello stile originale tramite Gemini Lyria
    e applica il mastering adattivo Python (`adaptive_master.py`).
    """
    dest = Path(destination_folder)
    dest.mkdir(parents=True, exist_ok=True)
    slug = song_data["slug"]
    music_prompt = (
        f"Style & Arrangement:\n{song_data.get('music_specifications', '')}\n\n"
        f"Lyrics & Structure:\n{song_data.get('lyrics_arrangement', '')}"
    )

    def _gemini_music():
        if client is None:
            raise RuntimeError("GOOGLE_API_KEY mancante per generazione audio Gemini Lyria.")
        cfg = (
            genai_types.GenerateContentConfig(response_modalities=["AUDIO", "TEXT"])
            if genai_types is not None
            else {"response_modalities": ["AUDIO", "TEXT"]}
        )
        r = client.models.generate_content(model=MUSIC_MODEL, contents=music_prompt, config=cfg)
        return r, MUSIC_MODEL

    resp, used_model = free_ai_router.generate_with_free_cascade(
        _gemini_music,
        model=MUSIC_MODEL,
        contents=music_prompt,
        config={"response_modalities": ["AUDIO", "TEXT"]},
        task_kind="song_audio",
        prefer_free=True,
    )
    usage.record_response(used_model, resp, extra_kind="audio")

    audio_bytes = None
    audio_mime = "audio/wav"
    cands = getattr(resp, "candidates", None) or []
    if cands:
        parts = getattr(getattr(cands[0], "content", None), "parts", None) or []
        for part in parts:
            inline = getattr(part, "inline_data", None)
            if inline and getattr(inline, "data", None):
                mime = str(getattr(inline, "mime_type", "") or "audio/wav").lower()
                if mime.startswith("audio/") or len(inline.data) > 10_000:
                    audio_bytes = bytes(inline.data)
                    audio_mime = mime
                    break

    if not audio_bytes:
        return None, used_model

    ext = "mp3" if "mpeg" in audio_mime or "mp3" in audio_mime else "wav"
    raw_audio = dest / f"{slug}_raw.{ext}"
    raw_audio.write_bytes(audio_bytes)
    final_audio = str(raw_audio)

    # Mastering adattivo in Python se adaptive_master.py e' disponibile
    try:
        import adaptive_master

        master_out = dest / f"{slug}_master.wav"
        if hasattr(adaptive_master, "master_audio"):
            adaptive_master.master_audio(str(raw_audio), str(master_out), genre=genre)
            if master_out.exists() and master_out.stat().st_size > 10_000:
                final_audio = str(master_out)
                print(f"🎚️ Mastering adattivo Python completato: {final_audio}")
    except Exception as exc:
        print(f"ℹ️ Mastering adattivo saltato (uso traccia generata): {str(exc)[:120]}")

    return final_audio, used_model


def run_autonomous_translation(
    *,
    title: str,
    prompt: str,
    genre: str = "Pop / Dance",
    market: str = "Italian",
    summary: str = "",
    idea_id: str = "",
    output_dir: str | Path = OUTPUT_DIR,
    history_path: str | Path = TRANSLATION_HISTORY_FILE,
) -> dict[str, Any]:
    dest = Path(output_dir)
    dest.mkdir(parents=True, exist_ok=True)
    usage = RunUsageTracker("translate_song_autonomous.py")

    api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
    client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"}) if (genai is not None and api_key) else None

    print(f"🚀 [Autonomous Translation] Avvio per: {title} ({market} | {genre})")
    song_data = phase_1_adapt_song_translation(
        client,
        title=title,
        original_prompt=prompt,
        genre=genre,
        market=market,
        summary=summary,
        usage=usage,
        history_path=history_path,
    )
    slug = song_data["slug"]
    (dest / f"{slug}_gemini_composition.txt").write_text(
        f"=== ORIGINAL STYLE ANALYSIS ===\n{song_data.get('original_style_notes', '')}\n\n"
        f"=== GEMINI MUSIC SPECIFICATIONS ===\n{song_data.get('music_specifications', '')}\n\n"
        f"=== GEMINI LYRICS & ARRANGEMENT ===\n{song_data.get('lyrics_arrangement', '')}\n",
        encoding="utf-8",
    )
    (dest / f"{slug}_image_prompt.txt").write_text(
        str(song_data.get("cover_art_prompt") or ""), encoding="utf-8"
    )

    image_path, image_model = phase_2_generate_inspired_cover(
        client,
        cover_prompt=str(song_data.get("cover_art_prompt") or ""),
        song_slug=slug,
        destination_folder=dest,
        usage=usage,
    )
    audio_path, audio_model = phase_3_generate_translated_audio(
        client,
        song_data=song_data,
        genre=genre,
        destination_folder=dest,
        usage=usage,
    )

    video_info: dict[str, Any] = {"videos": [], "srt_path": "", "cues_count": 0, "duration_s": 0.0, "lyric_coverage": 0.0}
    if image_path and audio_path:
        video_info = lyric_visualizer.create_promo_lyric_videos(
            image_path=image_path,
            audio_path=audio_path,
            lyrics_text=str(song_data.get("lyrics_arrangement") or ""),
            song_slug=slug,
            display_title=str(song_data.get("display_title") or title),
            destination_folder=dest,
        )

    score, issues = evaluate_translation_run(
        lyrics_text=str(song_data.get("lyrics_arrangement") or ""),
        image_path=image_path,
        audio_duration_s=float(video_info.get("duration_s") or 0.0),
        lyric_coverage=float(video_info.get("lyric_coverage") or 0.0),
    )

    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "idea_id": idea_id,
        "title": title,
        "slug": slug,
        "market": market,
        "genre": genre,
        "text_model": song_data.get("text_model_used", ""),
        "image_model": image_model,
        "audio_model": audio_model,
        "overall_score": score,
        "issues": issues,
        "duration_s": video_info.get("duration_s", 0.0),
        "cues_count": video_info.get("cues_count", 0),
        "lyric_coverage": video_info.get("lyric_coverage", 0.0),
        "videos": video_info.get("videos", []),
        "srt_path": video_info.get("srt_path", ""),
    }
    persist_translation_run(record, history_path=history_path)
    (dest / "translation_summary.json").write_text(
        json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    usage.log_and_persist()
    print(
        f"✅ [Autonomous Translation] Completata: score={score}/100 | "
        f"text={record['text_model']} | cover={image_model} | audio={audio_model} | "
        f"video={len(video_info.get('videos', []))}"
    )
    return record


def main() -> None:
    title = os.environ.get("SONG_TITLE_INPUT", "").strip() or "Canzone Tradotta"
    prompt = os.environ.get("USER_PROMPT_INPUT", "").strip()
    if not prompt:
        raise ValueError("USER_PROMPT_INPUT è vuoto.")
    run_autonomous_translation(
        title=title,
        prompt=prompt,
        genre=os.environ.get("USER_GENRE_INPUT", "Pop / Dance").strip(),
        market=os.environ.get("MARKET", "Italian").strip(),
        summary=os.environ.get("SONG_SUMMARY_INPUT", "").strip(),
        idea_id=os.environ.get("IDEA_ID", "").strip(),
    )


if __name__ == "__main__":
    main()
