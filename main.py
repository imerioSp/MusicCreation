import colorsys
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
import io
import json
import os
import re
import subprocess
import tempfile
import time

from google import genai
from google.genai import types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload
import imageio_ffmpeg
from moviepy import AudioFileClip, VideoClip
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont
from pydantic import BaseModel

import audio_video_variants as avv
from core_utils import atomic_write_json, load_json_safe
import shorts_retention_engine as sre
import smart_scheduler
from usage_tracker import RunUsageTracker
import ai_config

# ============================================================
# CONFIGURAZIONE DA VARIABILI D'AMBIENTE (GITHUB ACTIONS)
# ============================================================
API_KEY = os.environ.get("GOOGLE_API_KEY")
if not API_KEY:
    raise ValueError("Manca la variabile d'ambiente GOOGLE_API_KEY.")

client = genai.Client(api_key=API_KEY, http_options={"api_version": "v1beta"})

TEXT_MODEL = "gemini-3.8-flash"
IMAGE_MODEL = "gemini-3.1-flash-lite-image"
MUSIC_MODEL = "lyria-3.5"

USER_PROMPT_INPUT = os.environ.get("USER_PROMPT_INPUT", "").strip()
USER_GENRE_INPUT = os.environ.get("USER_GENRE_INPUT", "Phonk").strip()
MARKET = os.environ.get("MARKET", "Italian").strip()
ARTIST_NAME = os.environ.get("ARTIST_NAME", "").strip()
IDEA_ID = os.environ.get("IDEA_ID", "").strip()
OUTPUT_DIR = "output"
PROMPTS_FILE = "prompts.json"
HISTORY_FILE = "history.json"


# ============================================================
# UTILITY: RETRY AUTOMATICO API
# ============================================================
def _run_ffmpeg(cmd, label):
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as e:
        print(f"[!] Errore FFmpeg ({label}):\n{e.stderr}")
        raise


_USAGE = RunUsageTracker("main.py")


def _call_with_retry(fn, label, retries=3, delays=(5, 15, 30)):
    last_err = None
    for attempt in range(retries):
        try:
            return fn()
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                wait = delays[min(attempt, len(delays) - 1)]
                print(f"[!] {label} fallito (tentativo {attempt + 1}/{retries}): {e}. Riprovo tra {wait}s...")
                time.sleep(wait)
    raise RuntimeError(f"{label} fallito dopo {retries} tentativi: {last_err}") from last_err


# ============================================================
# SCHEMA JSON PER FASE 1 (STRUCTURED OUTPUT)
# ============================================================
class SongPackage(BaseModel):
    title: str
    bpm: int
    key: str
    mood: str
    music_specifications: str
    lyrics_and_arrangement: str
    youtube_titles: list[str]
    youtube_description: str
    tiktok_caption: str
    instagram_caption: str
    threads_post: str
    hashtags: list[str]
    thumbnail_hook: str
    cover_art_prompt: str = ""


def _load_learned_block(section, channel_key=None):
    if not os.path.exists(PROMPTS_FILE):
        return ""
    try:
        with open(PROMPTS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        node = data.get(section, {})
        if channel_key:
            node = node.get(channel_key, {})
        rules = node.get("learned_guidelines", [])
        examples = node.get("top_examples", [])
        lines = []
        if rules:
            lines.append("\nLearned optimization guidelines (apply strictly):")
            lines.extend(f"- {r}" for r in rules)
        if examples:
            lines.append(f"Top performing benchmarks: {', '.join(examples)}")
        return "\n".join(lines)
    except Exception:
        return ""


def _get_prompt_version():
    if not os.path.exists(PROMPTS_FILE):
        return 1
    try:
        with open(PROMPTS_FILE, "r", encoding="utf-8") as f:
            return int(json.load(f).get("version", 1))
    except Exception:
        return 1


_IS_TRANSLATION = any(k in USER_PROMPT_INPUT.lower() for k in ("traduz", "versione", "translate", "translation", "cover"))
_CHANNEL_KEY = "itphonk" if "itphonk" in ARTIST_NAME.lower() else ("traduzioni" if _IS_TRANSLATION else "spim")
_LEARNED_SONGWRITING = _load_learned_block("songwriting", _CHANNEL_KEY)
_LEARNED_COVER = _load_learned_block("cover_art")

# ============================================================
# SYSTEM PROMPTS
# ============================================================
SYSTEM_PROMPT_SONGWRITER = f"""
You are an Elite AI Songwriter and Gemini Music Director specializing in creating viral music concepts.

IMPORTANT: All production notes, music specifications, and arrangement cues MUST be written in English.
The song lyrics MUST be written in the language/dialect of {MARKET}.

Advanced virality guidelines:
- Rapid Hook (3-5 seconds): the Intro must contain an unusual audio element, a verbal hook or a bizarre drop.
- Aesthetic/Semantic Contrast: pair silly/frustrating lyrics with epic, professional production.
- Memeable Sections (UGC-Friendly): insert Break + Drop for creator transitions.
- POV Identification: first person, relatable micro-experiences with a humorous twist.

Populate all fields of the JSON schema:
- title: Catchy, short viral song title.
- bpm: Integer BPM matching the genre.
- key: Musical key (e.g. "F Minor").
- mood: Short mood description.
- music_specifications: Detailed musical description for Lyria Audio generation (tempo, instruments, drums, bass, synth, vocal style, progression, production).
- lyrics_and_arrangement: Full song structure ([Intro], [Chorus], [Verse 1], [Pre-Chorus], [Chorus], [Verse 2], [Bridge], [Chorus], [Outro]) with English production cues and lyrics in {MARKET}.
- youtube_titles: 3 high-CTR mobile-friendly YouTube titles (45-65 chars, exact meme/keyword in first 35 chars, no clickbait spam).
- youtube_description: Complete SEO-friendly YouTube description in {MARKET} with primary hook in the first 2 lines and max 3-5 targeted hashtags at the end.
- tiktok_caption: TikTok SEO caption in {MARKET}. Put the exact searchable query (song title + meme/genre + use-case) in the first 100 chars, add a short comment/save CTA, and end with 3-5 niche hashtags (NO generic #fyp/#foryou/#viral).
- instagram_caption: Instagram Reels SEO caption in {MARKET}. Strong 1st-line hook (<90 chars), 2-3 natural keyword-rich lines for IG Search, a DM-share CTA ("Send this to..."), and 3-5 targeted hashtags at the end.
- threads_post: Conversational Threads post in {MARKET} (max 320 chars so a YouTube link fits under 500 chars). Include natural keywords and a direct question to spark replies. Use MAX 1 hashtag (or zero) — never hashtag-stuff on Threads.
- hashtags: 10 targeted hashtags (without the # symbol).
- thumbnail_hook: 2 to 3 ultra-punchy uppercase words in {MARKET} for a high-CTR YouTube thumbnail (e.g. "BASSI ASSURDI", "NON CLICCARE", "TROPPO FORTE").
- cover_art_prompt: Single detailed English image prompt for a 3000x3000px 1:1 album cover (iconic central focal subject readable at 64x64px, dramatic rim lighting, saturated dual-tone palette with 1 dominant accent color, explicitly "no text inside the image, no watermarks, 3000x3000px").
{_LEARNED_SONGWRITING}
{_LEARNED_COVER}
"""

SYSTEM_PROMPT_COVER_ART = """
You are an Elite AI Art Director specializing in viral album cover art.
Given the song details, produce ONE single, detailed image-generation prompt in English
for an ultra-high-resolution 3000x3000px album cover.

Structure the prompt across 5 studio layers:
1. Iconic Central Subject: bold, expressive focal subject readable even as a tiny 64x64px mobile thumbnail on Spotify.
2. Camera & Framing: centered 1:1 editorial key art, shallow depth of field, clean uncluttered background.
3. Lighting: dramatic rim lighting and crisp highlight/shadow separation.
4. Color Script: saturated dual-tone complementary palette with one dominant accent color (so the audio visualizer pops).
5. Technical Constraints: explicitly state "no text inside the image", "no watermarks", and "3000x3000px resolution".
- Return ONLY the final image prompt in English. No commentary, no markdown.
""" + _LEARNED_COVER


# ============================================================
# PHASE 1 — SONG GENERATION (STRUCTURED JSON + SOCIAL PACK)
# ============================================================
def phase_1_generate_song(theme, genre, destination_folder):
    print("\n=== PHASE 1: Songwriting, Struttura Audio & Social Pack ===")
    prompt = f"Write a full viral song package based on the following theme. Musical style: {genre}.\n\nTheme: {theme}"

    def _gen_song():
        r = ai_config.smart_generate_content(client, 
            model=TEXT_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT_SONGWRITER,
                response_mime_type="application/json",
                response_schema=SongPackage,
            ),
        )
        _USAGE.record_response(TEXT_MODEL, r, extra_kind="text")
        if r.parsed is None:
            raise ValueError("Phase 1: risposta Gemini vuota (parsed=None).")
        return r.parsed

    pkg: SongPackage = _call_with_retry(_gen_song, label="Phase 1 (Songwriting)")
    raw_slug = re.sub(r"[^a-zA-Z0-9_\s-]", "", pkg.title.strip())
    song_slug = re.sub(r"\s+", "_", raw_slug).lower() or "viral_song"

    print(f"-> Titolo: {pkg.title} (slug: {song_slug}) | {pkg.bpm} BPM | {pkg.key}")

    full_composition = (
        f"=== GEMINI MUSIC SPECIFICATIONS ===\n"
        f"Title: {pkg.title} | Genre: {genre} | Tempo: {pkg.bpm} BPM | Key: {pkg.key} | Mood: {pkg.mood}\n"
        f"{pkg.music_specifications}\n\n"
        f"=== GEMINI LYRICS & ARRANGEMENT ===\n"
        f"{pkg.lyrics_and_arrangement}\n"
    )

    path_details = os.path.join(destination_folder, f"{song_slug}_gemini_composition.txt")
    with open(path_details, "w", encoding="utf-8") as f:
        f.write(full_composition)
    print(f"-> Composizione salvata in: {path_details}")

    tags_str = " ".join(f"#{t.lstrip('#').replace(' ', '')}" for t in pkg.hashtags)
    social_pack = (
        "=== YOUTUBE TITLES ===\n"
        + "\n".join(f"{i + 1}. {t}" for i, t in enumerate(pkg.youtube_titles))
        + f"\n\n=== YOUTUBE DESCRIPTION ===\n{pkg.youtube_description}\n\n{tags_str}\n\n"
        f"=== TIKTOK CAPTION ===\n{pkg.tiktok_caption.strip()}\n\n"
        f"=== INSTAGRAM REELS CAPTION ===\n{pkg.instagram_caption.strip()}\n\n"
        f"=== THREADS POST ===\n{pkg.threads_post.strip()}\n"
    )
    path_social = os.path.join(destination_folder, f"{song_slug}_social_pack.txt")
    with open(path_social, "w", encoding="utf-8") as f:
        f.write(social_pack)
    print(f"-> Social pack salvato in: {path_social}")

    return {
        "slug": song_slug,
        "display_title": pkg.title.strip(),
        "bpm": pkg.bpm,
        "style": genre,
        "lyrics": full_composition,
        "youtube_title": pkg.youtube_titles[0] if pkg.youtube_titles else pkg.title.strip(),
        "youtube_description": pkg.youtube_description,
        "hashtags": [t.lstrip("#").replace(" ", "") for t in pkg.hashtags],
        "thumbnail_hook": pkg.thumbnail_hook.strip().upper(),
        "cover_art_prompt": str(pkg.cover_art_prompt or "").strip(),
    }


# ============================================================
# PHASE 2 — COVER ART PROMPT (RIUSA FASE 1 PER RISPARMIARE TOKEN)
# ============================================================
def phase_2_cover_art_prompt(song_data, destination_folder):
    print("\n=== PHASE 2: Creazione Prompt per Copertina ===")
    image_prompt = str(song_data.get("cover_art_prompt") or "").strip()

    if len(image_prompt) >= 40:
        print("-> Riutilizzato cover_art_prompt generato in Fase 1 (0 token extra).")
    else:
        prompt = (
            f"Create the best possible image-generation prompt for a 1:1 square album cover "
            f"(target 3000x3000px). Genre: {song_data['style']}. Title: {song_data['display_title']}\n"
            f"Lyrics:\n{song_data['lyrics'][:1200]}"
        )

        def _gen_cover_prompt():
            r = ai_config.smart_generate_content(client, 
                model=TEXT_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT_COVER_ART),
            task_kind="song_lyrics", min_text_chars=80)
            _USAGE.record_response(TEXT_MODEL, r, extra_kind="text")
            if not r.text or not r.text.strip():
                raise ValueError("Phase 2: risposta Gemini vuota.")
            return r.text.strip()

        image_prompt = _call_with_retry(_gen_cover_prompt, label="Phase 2 (Cover Prompt)")

    print(f"Prompt Generato:\n{image_prompt}\n")
    path = os.path.join(destination_folder, f"{song_data['slug']}_image_prompt.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(image_prompt)
    return image_prompt


# ============================================================
# PHASE 3 — IMAGEN RENDER (3000x3000px)
# ============================================================
def phase_3_generate_cover(image_prompt, song_slug, destination_folder):
    print("\n=== PHASE 3: Generazione Copertina (3000x3000px) ===")
    image_result = _call_with_retry(
        lambda: ai_config.smart_generate_content(client, 
            model=IMAGE_MODEL,
            contents=f"Generate a high-fidelity image in high resolution of 3000x3000px matching this description: {image_prompt}",
        prefer_free=False, task_kind="media_gemini"),
        label="Phase 3 (Cover Image)",
    )
    _USAGE.record_response(IMAGE_MODEL, image_result, extra_kind="image")

    image_bytes = None
    if image_result.candidates and image_result.candidates[0].content.parts:
        for part in image_result.candidates[0].content.parts:
            if part.inline_data:
                image_bytes = part.inline_data.data
                break

    if not image_bytes:
        raise RuntimeError("Nessuna immagine restituita dal modello nella Fase 3.")

    image = Image.open(io.BytesIO(image_bytes))
    if image.mode != "RGB":
        image = image.convert("RGB")
    if image.size != (3000, 3000):
        print("-> Ridimensionamento immagine a 3000x3000px...")
        image = image.resize((3000, 3000), Image.Resampling.LANCZOS)

    path_cover = os.path.join(destination_folder, f"{song_slug}_cover.jpg")
    image.save(path_cover, "JPEG", quality=95)
    print(f"-> Copertina High-Res salvata in: {path_cover}")
    return path_cover


# ============================================================
# PHASE 4 — GENERAZIONE MUSICA CON LYRIA (WAV 24-BIT + LOUDNORM)
# ============================================================
def phase_4_generate_music_lyria(song_data, destination_folder):
    print(f"\n=== PHASE 4: Generazione Musica con Lyria ({MUSIC_MODEL}) ===")
    lyria_prompt = (
        f"Generate a full viral {song_data['style']} song following these exact musical specifications and lyrics:\n\n"
        f"{song_data['lyrics']}"
    )

    resp = _call_with_retry(
        lambda: ai_config.smart_generate_content(client, 
            model=MUSIC_MODEL,
            contents=lyria_prompt,
            config=types.GenerateContentConfig(response_modalities=["AUDIO", "TEXT"]),
        prefer_free=False, task_kind="media_gemini"),
        label="Phase 4 (Lyria Audio)",
    )
    _USAGE.record_response(MUSIC_MODEL, resp, extra_kind="audio")

    audio_bytes = None
    mime_type = "audio/wav"
    if resp.candidates and resp.candidates[0].content.parts:
        for part in resp.candidates[0].content.parts:
            if part.inline_data and part.inline_data.mime_type.startswith("audio/"):
                audio_bytes = part.inline_data.data
                mime_type = part.inline_data.mime_type
                break

    if not audio_bytes:
        raise RuntimeError("Nessun file audio restituito da Lyria nella Fase 4.")

    ext = "wav" if "wav" in mime_type else "mp3"
    temp_raw_path = os.path.join(destination_folder, f"{song_data['slug']}_temp_raw.{ext}")
    with open(temp_raw_path, "wb") as f:
        f.write(audio_bytes)
    print(f"-> Sorgente Lyria ricevuta ({mime_type})")

    wav_path = os.path.join(destination_folder, f"{song_data['slug']}_studio_24bit.wav")
    try:
        _run_ffmpeg(
            [
                imageio_ffmpeg.get_ffmpeg_exe(), "-y",
                "-i", temp_raw_path,
                "-vn",
                "-af", "loudnorm=I=-11:TP=-1.0:LRA=7",
                "-ar", "44100",
                "-ac", "2",
                "-c:a", "pcm_s24le",
                wav_path,
            ],
            label="Phase 4 loudnorm",
        )
    finally:
        if os.path.exists(temp_raw_path):
            os.remove(temp_raw_path)

    print(f"-> Audio WAV 24-bit normalizzato salvato in: {wav_path}")
    return wav_path


# ============================================================
# PHASE 4B — VARIANTI PHONK (CON LIMITER ANTI-CLIPPING)
# ============================================================
def phase_4b_create_phonk_variants(wav_path, song_slug, destination_folder):
    print("\n=== PHASE 4B: Generazione Varianti Phonk (WAV 24-bit + Limiter) ===")
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    variants = {
        "funk": "asetrate=44100*1.06,aresample=44100,equalizer=f=75:t=q:w=1:g=4.5,acompressor=threshold=-12dB:ratio=3:attack=5:release=80,alimiter=limit=0.95",
        "slowed": "asetrate=44100*0.85,aresample=44100,alimiter=limit=0.95",
        "reverb": "aecho=0.8:0.88:40|65:0.35|0.25,alimiter=limit=0.95",
        "ultra_slowed": "asetrate=44100*0.72,aresample=44100,aecho=0.8:0.88:50:0.3,alimiter=limit=0.95",
    }

    created = []
    for name, af_filter in variants.items():
        out_path = os.path.join(destination_folder, f"{song_slug}_{name}_24bit.wav")
        _run_ffmpeg(
            [
                ffmpeg_exe, "-y",
                "-i", wav_path,
                "-vn",
                "-af", af_filter,
                "-ar", "44100",
                "-ac", "2",
                "-c:a", "pcm_s24le",
                out_path,
            ],
            label=f"Phase 4B {name}",
        )
        print(f"-> Variante '{name}' salvata in: {out_path}")
        created.append(out_path)
    return created


def phase_4b_create_dance_variants(wav_path, song_slug, destination_folder):
    print("\n=== PHASE 4B: Generazione Variante Sped Up (Dance / Hard Techno) ===")
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    out_path = os.path.join(destination_folder, f"{song_slug}_sped_up_24bit.wav")
    _run_ffmpeg(
        [
            ffmpeg_exe, "-y",
            "-i", wav_path,
            "-vn",
            "-af", "asetrate=44100*1.09,aresample=44100,alimiter=limit=0.95",
            "-ar", "44100",
            "-ac", "2",
            "-c:a", "pcm_s24le",
            out_path,
        ],
        label="Phase 4B sped_up",
    )
    print(f"-> Variante 'sped_up' salvata in: {out_path}")
    return [out_path]


# ============================================================
# PHASE 5 — MUSIC VISUALIZER 2.0 (PARALLELO, 60FPS, HQ)
# ============================================================
def _extract_accent_color(image):
    """Estrae un colore vibrante dalla copertina per le barre del visualizer."""
    small = image.resize((64, 64), Image.Resampling.BILINEAR)
    pixels = np.array(small).reshape(-1, 3) / 255.0
    best_rgb = (255, 255, 255)
    best_score = -1.0
    for r, g, b in pixels[::4]:
        h, s, v = colorsys.rgb_to_hsv(r, g, b)
        score = s * v
        if score > best_score and v > 0.35:
            best_score = score
            rr, gg, bb = colorsys.hsv_to_rgb(h, min(1.0, max(0.65, s)), min(1.0, max(0.85, v)))
            best_rgb = (int(rr * 255), int(gg * 255), int(bb * 255))
    return best_rgb


def _load_font(size):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _analyze_audio_for_visualizer(audio_clip, fps=60, num_bars=28):
    sr = 22050
    samples = audio_clip.to_soundarray(fps=sr)
    if samples.ndim == 2:
        samples = samples.mean(axis=1)

    duration = audio_clip.duration
    n_frames = int(np.ceil(duration * fps)) + 1
    win_size = 1024
    hop = max(1, int(sr / fps))

    bass_env = np.zeros(n_frames, dtype=np.float32)
    bars_env = np.zeros((n_frames, num_bars), dtype=np.float32)

    freqs = np.fft.rfftfreq(win_size, d=1.0 / sr)
    bass_mask = (freqs >= 30) & (freqs <= 160)
    bar_edges = np.geomspace(50, 8000, num_bars + 1)
    window = np.hanning(win_size)

    for i in range(n_frames):
        start = i * hop
        chunk = samples[start : start + win_size]
        if len(chunk) < win_size:
            chunk = np.pad(chunk, (0, win_size - len(chunk)))

        spec = np.abs(np.fft.rfft(chunk * window))
        bass_env[i] = np.mean(spec[bass_mask]) if np.any(bass_mask) else 0.0

        for b in range(num_bars):
            m = (freqs >= bar_edges[b]) & (freqs < bar_edges[b + 1])
            bars_env[i, b] = np.mean(spec[m]) if np.any(m) else 0.0

    bass_max = np.percentile(bass_env, 98) or 1.0
    bass_env = np.clip(bass_env / bass_max, 0.0, 1.0)

    bars_max = np.percentile(bars_env, 98) or 1.0
    bars_env = np.clip(bars_env / bars_max, 0.0, 1.0)

    for i in range(1, n_frames):
        bass_env[i] = 0.65 * bass_env[i] + 0.35 * bass_env[i - 1]
        bars_env[i] = 0.60 * bars_env[i] + 0.40 * bars_env[i - 1]

    return bass_env, bars_env


def _render_visualizer_worker(args):
    image_path, audio_path, bass_env, bars_env, output_path, size, fps, display_title, artist_name = args
    width, height = size
    is_vertical = height > width

    orig = Image.open(image_path).convert("RGB")
    accent_color = _extract_accent_color(orig)

    bg_scale = max(width / orig.width, height / orig.height)
    bg_w, bg_h = int(orig.width * bg_scale), int(orig.height * bg_scale)
    bg = orig.resize((bg_w, bg_h), Image.Resampling.LANCZOS)
    left = (bg_w - width) // 2
    top = (bg_h - height) // 2
    bg = bg.crop((left, top, left + width, top + height))
    bg = bg.filter(ImageFilter.GaussianBlur(radius=34))
    bg = ImageEnhance.Brightness(bg).enhance(0.35)

    title_font = _load_font(54 if is_vertical else 44)
    artist_font = _load_font(34 if is_vertical else 28)

    base_cover_size = int(width * 0.70) if is_vertical else int(height * 0.52)
    cover_center_x = width // 2
    cover_center_y = int(height * 0.38) if is_vertical else int(height * 0.40)

    shadow_pad = 40
    shadow_size = base_cover_size + shadow_pad * 2
    shadow = Image.new("RGBA", (shadow_size, shadow_size), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    sdraw.rounded_rectangle(
        [shadow_pad, shadow_pad, shadow_size - shadow_pad, shadow_size - shadow_pad],
        radius=16,
        fill=(0, 0, 0, 175),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=22))
    bg_rgba = bg.convert("RGBA")
    bg_rgba.alpha_composite(shadow, (cover_center_x - shadow_size // 2, cover_center_y - shadow_size // 2 + 12))
    bg = bg_rgba.convert("RGB")

    num_bars = bars_env.shape[1]
    vis_width = int(width * 0.76) if is_vertical else int(width * 0.52)
    vis_start_x = (width - vis_width) // 2
    vis_base_y = cover_center_y + (base_cover_size // 2) + (200 if is_vertical else 145)
    max_bar_h = 150 if is_vertical else 105
    bar_slot = vis_width / num_bars
    bar_w = max(4, int(bar_slot * 0.62))

    bg_draw = ImageDraw.Draw(bg)
    text_y = vis_base_y + (55 if is_vertical else 35)
    bg_draw.text((width // 2, text_y), display_title, font=title_font, fill=(255, 255, 255), anchor="mm")
    bg_draw.text((width // 2, text_y + (58 if is_vertical else 46)), artist_name, font=artist_font, fill=(200, 200, 200), anchor="mm")

    prog_y = text_y + (110 if is_vertical else 85)
    prog_x0, prog_x1 = vis_start_x, vis_start_x + vis_width
    bg_draw.rounded_rectangle([prog_x0, prog_y, prog_x1, prog_y + 6], radius=3, fill=(90, 90, 90))

    cache_steps = 25
    cover_cache = []
    for k in range(cache_steps):
        scale = 1.0 + 0.08 * (k / (cache_steps - 1))
        sz = int(base_cover_size * scale)
        cover_cache.append(orig.resize((sz, sz), Image.Resampling.LANCZOS))

    n_frames = len(bass_env)
    audio_clip = AudioFileClip(audio_path)
    duration = audio_clip.duration

    def make_frame(t):
        idx = min(int(t * fps), n_frames - 1)
        bass = float(bass_env[idx])
        bars = bars_env[idx]

        frame = bg.copy()

        cache_idx = min(cache_steps - 1, int(bass * (cache_steps - 1)))
        cov = cover_cache[cache_idx]
        cur_size = cov.width

        shake_amp = 10.0 * max(0.0, bass - 0.35)
        dx = int(np.sin(idx * 2.3) * shake_amp)
        dy = int(np.cos(idx * 3.1) * shake_amp)
        frame.paste(cov, (cover_center_x - cur_size // 2 + dx, cover_center_y - cur_size // 2 + dy))

        draw = ImageDraw.Draw(frame)
        for b in range(num_bars):
            bh = max(6, int(bars[b] * max_bar_h))
            x0 = int(vis_start_x + b * bar_slot)
            x1 = x0 + bar_w
            draw.rounded_rectangle([x0, vis_base_y - bh, x1, vis_base_y], radius=bar_w // 2, fill=accent_color)

        progress = min(1.0, max(0.0, t / duration)) if duration > 0 else 0.0
        cur_prog_x = int(prog_x0 + vis_width * progress)
        if cur_prog_x > prog_x0 + 4:
            draw.rounded_rectangle([prog_x0, prog_y, cur_prog_x, prog_y + 6], radius=3, fill=accent_color)

        return np.array(frame)

    video_clip = VideoClip(make_frame, duration=duration).with_audio(audio_clip)
    try:
        video_clip.write_videofile(
            output_path,
            fps=fps,
            codec="libx264",
            audio_codec="aac",
            audio_bitrate="320k",
            preset="medium",
            ffmpeg_params=["-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
            temp_audiofile=os.path.join(tempfile.gettempdir(), f"temp-audio-{width}x{height}.m4a"),
            remove_temp=True,
        )
        print(f"-> Video visualizer HQ salvato in: {output_path}")
    finally:
        video_clip.close()
        audio_clip.close()
    return output_path


def _find_hook_start_time(bass_env, fps=60, clip_duration=18.0):
    """Trova il secondo di inizio con energia bassi massima per una clip da clip_duration secondi."""
    n = len(bass_env)
    total_dur = n / float(fps)
    if total_dur <= clip_duration + 1.0:
        return 0.0
    win = max(1, int(clip_duration * fps))
    cumsum = np.cumsum(np.insert(bass_env, 0, 0.0))
    window_sums = cumsum[win:] - cumsum[:-win]
    min_idx = min(int(2 * fps), max(0, len(window_sums) - 1))
    best_idx = int(np.argmax(window_sums[min_idx:])) + min_idx
    return round(best_idx / float(fps), 2)


def _create_short_hook_clip(
    vertical_video_path,
    bass_env,
    fps,
    output_path,
    clip_duration=18.0,
    song_data=None,
    genre="",
    srt_path=None,
):
    start_sec = _find_hook_start_time(bass_env, fps=fps, clip_duration=clip_duration)
    res = sre.render_retention_short_clip(
        vertical_video_path,
        bass_env,
        raw_start_sec=start_sec,
        fps=fps,
        output_path=output_path,
        song_data=song_data,
        genre=genre,
        clip_duration=clip_duration,
        srt_path=srt_path,
        clip_label="A",
    )
    print(f"-> Short Hook Clip A (da {res['start_sec']}s, loop {res['duration_sec']}s) salvato in: {output_path}")
    return output_path


def phase_5_create_promo_videos(image_path, audio_path, song_data, destination_folder):
    print("\n=== PHASE 5: Creazione Video Music Visualizer 2.0 HQ (Parallelo 60fps) ===")
    fps = 60
    artist = "ItPhonk" if ARTIST_NAME.strip().lower() == "itphonk" else (ARTIST_NAME or "spim ai project")

    audio_clip = AudioFileClip(audio_path)
    try:
        print("-> Analisi ritmo e spettro audio...")
        bass_env, bars_env = _analyze_audio_for_visualizer(audio_clip, fps=fps)
    finally:
        audio_clip.close()

    tiktok_path = os.path.join(destination_folder, f"{song_data['slug']}_tiktok_9x16.mp4")
    youtube_path = os.path.join(destination_folder, f"{song_data['slug']}_youtube_16x9.mp4")

    tasks = [
        (image_path, audio_path, bass_env, bars_env, tiktok_path, (1080, 1920), fps, song_data["display_title"], artist),
        (image_path, audio_path, bass_env, bars_env, youtube_path, (1920, 1080), fps, song_data["display_title"], artist),
    ]

    print(f"-> Avvio rendering parallelo TikTok 9:16 + YouTube 16:9 ({fps}fps, crf 18)...")
    with ProcessPoolExecutor(max_workers=2) as executor:
        list(executor.map(_render_visualizer_worker, tasks))

    srt_path = None
    try:
        total_dur_est = len(bass_env) / float(max(1, fps))
        timeline = sre.build_lyric_timeline(song_data, total_duration_sec=total_dur_est)
        if timeline:
            lang_s = _resolve_lang_code(MARKET) if "_resolve_lang_code" in globals() else "it"
            srt_candidate = os.path.join(destination_folder, f"{song_data['slug']}_{lang_s}_lyrics.srt")
            srt_path = sre.write_estimated_srt(timeline, srt_candidate)
            print(f"-> Sottotitoli SRT salvati in: {srt_path}")
    except Exception as srt_err:
        print(f"[!] Esportazione SRT saltata (non bloccante): {srt_err}")

    primary_start_sec = _find_hook_start_time(bass_env, fps=fps, clip_duration=18.0)
    short_hook_path = os.path.join(destination_folder, f"{song_data['slug']}_short_18s_9x16.mp4")
    _create_short_hook_clip(
        tiktok_path,
        bass_env,
        fps,
        short_hook_path,
        clip_duration=18.0,
        song_data=song_data,
        genre=song_data.get("style", ""),
        srt_path=srt_path,
    )

    if avv.ENABLE_BONUS_VARIANTS:
        try:
            clip_b_path = os.path.join(destination_folder, f"{song_data['slug']}_short_clipB_18s_9x16.mp4")
            avv.create_secondary_short_clip(
                tiktok_path,
                bass_env,
                primary_start_sec,
                fps,
                clip_b_path,
                clip_duration=18.0,
                song_data=song_data,
                genre=song_data.get("style", ""),
                srt_path=srt_path,
            )
        except Exception as cb_err:
            print(f"[!] Errore generazione Clip B 9:16 (non bloccante): {cb_err}")

    return [short_hook_path, youtube_path]


# ============================================================
# PHASE 5B — MINIATURE HIGH-CTR (16:9 YOUTUBE + 9:16 REELS/TIKTOK)
# ============================================================
def _draw_wrapped_stroked_text(draw, text, font, x, y, max_w, fill, stroke_fill=(0, 0, 0), stroke_w=8, align="left"):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        test = f"{cur} {w}".strip()
        if draw.textlength(test, font=font) <= max_w or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)

    bbox = font.getbbox("Ag")
    line_h = int((bbox[3] - bbox[1]) * 1.25)
    for i, line in enumerate(lines[:3]):
        ly = y + i * line_h
        lx = x if align == "left" else x - int(draw.textlength(line, font=font) // 2)
        draw.text(
            (lx, ly),
            line,
            font=font,
            fill=fill,
            stroke_width=stroke_w,
            stroke_fill=stroke_fill,
        )
    return y + len(lines[:3]) * line_h


def phase_5b_create_thumbnails(image_path, song_data, destination_folder):
    print("\n=== PHASE 5B: Generazione Miniature High-CTR (16:9 + 9:16) ===")
    orig = Image.open(image_path).convert("RGB")
    accent = _extract_accent_color(orig)
    artist = "ItPhonk" if ARTIST_NAME.strip().lower() == "itphonk" else (ARTIST_NAME or "spim ai project")
    hook = song_data.get("thumbnail_hook") or song_data["display_title"].upper()

    w, h = 1280, 720
    bg = orig.resize((w, w), Image.Resampling.LANCZOS).crop((0, (w - h) // 2, w, (w + h) // 2))
    bg = bg.filter(ImageFilter.GaussianBlur(radius=18))
    bg = ImageEnhance.Brightness(bg).enhance(0.45)
    bg = ImageEnhance.Contrast(bg).enhance(1.25)

    cov_sz = 540
    cov = orig.resize((cov_sz, cov_sz), Image.Resampling.LANCZOS)
    cov_x, cov_y = w - cov_sz - 60, (h - cov_sz) // 2

    draw = ImageDraw.Draw(bg)
    draw.rounded_rectangle([cov_x - 8, cov_y - 8, cov_x + cov_sz + 8, cov_y + cov_sz + 8], radius=20, fill=accent)
    bg.paste(cov, (cov_x, cov_y))

    badge_font = _load_font(34)
    badge_text = f" {song_data['style'].upper()} • {artist.upper()} "
    bw = int(draw.textlength(badge_text, font=badge_font)) + 28
    draw.rounded_rectangle([60, 75, 60 + bw, 130], radius=12, fill=accent)
    draw.text((74, 84), badge_text, font=badge_font, fill=(10, 10, 10))

    hook_font = _load_font(96)
    _draw_wrapped_stroked_text(draw, hook, hook_font, 60, 175, max_w=580, fill=(255, 255, 255), stroke_w=10)

    sub_font = _load_font(42)
    draw.text((60, 610), song_data["display_title"][:28], font=sub_font, fill=(235, 235, 235), stroke_width=5, stroke_fill=(0, 0, 0))

    thumb_16x9 = os.path.join(destination_folder, f"{song_data['slug']}_thumb_16x9.jpg")
    bg.save(thumb_16x9, "JPEG", quality=90, optimize=True)
    print(f"-> Miniatura YouTube 16:9 salvata in: {thumb_16x9}")

    vw, vh = 1080, 1920
    vbg = orig.resize((vh, vh), Image.Resampling.LANCZOS).crop(((vh - vw) // 2, 0, (vh + vw) // 2, vh))
    vbg = vbg.filter(ImageFilter.GaussianBlur(radius=22))
    vbg = ImageEnhance.Brightness(vbg).enhance(0.42)

    vcov_sz = 780
    vcov = orig.resize((vcov_sz, vcov_sz), Image.Resampling.LANCZOS)
    vcov_x, vcov_y = (vw - vcov_sz) // 2, 540

    vdraw = ImageDraw.Draw(vbg)
    vdraw.rounded_rectangle([vcov_x - 10, vcov_y - 10, vcov_x + vcov_sz + 10, vcov_y + vcov_sz + 10], radius=24, fill=accent)
    vbg.paste(vcov, (vcov_x, vcov_y))

    vhook_font = _load_font(104)
    _draw_wrapped_stroked_text(vdraw, hook, vhook_font, vw // 2, 230, max_w=920, fill=(255, 255, 255), stroke_w=12, align="center")

    vsub_font = _load_font(52)
    vdraw.text((vw // 2, 1410), song_data["display_title"][:26], font=vsub_font, fill=accent, anchor="mm", stroke_width=6, stroke_fill=(0, 0, 0))
    vdraw.text((vw // 2, 1485), artist.upper(), font=_load_font(36), fill=(240, 240, 240), anchor="mm", stroke_width=4, stroke_fill=(0, 0, 0))

    thumb_9x16 = os.path.join(destination_folder, f"{song_data['slug']}_thumb_9x16.jpg")
    vbg.save(thumb_9x16, "JPEG", quality=90, optimize=True)
    print(f"-> Copertina 9:16 salvata in: {thumb_9x16}")

    return {"16x9": thumb_16x9, "9x16": thumb_9x16}


# ============================================================
# PHASE 6 — UPLOAD AUTOMATICO SU YOUTUBE (ROUTING CANALE)
# ============================================================
def _get_youtube_service(is_itphonk):
    client_id = os.environ.get("YT_CLIENT_ID")
    client_secret = os.environ.get("YT_CLIENT_SECRET")
    token_env = "YT_REFRESH_TOKEN_ITPHONK" if is_itphonk else "YT_REFRESH_TOKEN_SPIM"
    refresh_token = os.environ.get(token_env)

    channel_label = "ItPhonk" if is_itphonk else "spim ai project"
    if not all([client_id, client_secret, refresh_token]):
        print(f"[!] Credenziali YouTube mancanti ({token_env}). Salto upload su {channel_label}.")
        return None, channel_label

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=None,
    )
    return build("youtube", "v3", credentials=creds), channel_label


MARKET_LANG_CODES = {
    "italian": "it",
    "italy": "it",
    "it": "it",
    "czech": "cs",
    "cs": "cs",
    "german": "de",
    "de": "de",
    "french": "fr",
    "fr": "fr",
    "spanish": "es",
    "es": "es",
    "polish": "pl",
    "pl": "pl",
    "greek": "el",
    "el": "el",
    "albanian": "sq",
    "sq": "sq",
    "romanian": "ro",
    "ro": "ro",
    "english": "en",
    "en": "en",
}


def _resolve_lang_code(market: str) -> str:
    # Confronto per parola intera: con la ricerca per sottostringa "it"/"es"
    # facevano match dentro "British", "Japanese", "Portuguese"...
    tokens = set(re.findall(r"[a-z]+", str(market or "Italian").lower()))
    for k, code in MARKET_LANG_CODES.items():
        if k in tokens:
            return code
    return "it"


def _format_yt_tags_500(tags, max_total_chars: int = 490, max_count: int = 25) -> list[str]:
    """Filtra e limita i tag rispettando il tetto YouTube di 500 caratteri totali (virgolette + virgole incluse)."""
    out = []
    seen = set()
    used = 0
    for raw in tags or []:
        t = re.sub(r"[<>]", "", str(raw or "").lstrip("#")).strip()
        t = re.sub(r"\s+", " ", t)
        if not t:
            continue
        key = t.lower()
        if key in seen:
            continue
        cost = len(t) + (2 if " " in t else 0) + (1 if out else 0)
        if used + cost > max_total_chars:
            continue
        seen.add(key)
        out.append(t)
        used += cost
        if len(out) >= max_count:
            break
    return out


def _strip_angle_brackets(text) -> str:
    """YouTube rifiuta titoli/descrizioni che contengono "<" o ">" (invalidTitle/invalidDescription)."""
    return re.sub(r"[<>]", "", str(text or ""))


def _enable_monetization_best_effort(youtube, video_id: str):
    """Tenta l'attivazione monetizzazione se supportata dall'account/API, senza mai bloccare l'upload."""
    try:
        if hasattr(youtube, "monetization") and hasattr(youtube.monetization(), "update"):
            youtube.monetization().update(
                body={"videoId": video_id, "monetizationStatus": "enabled"}
            ).execute()
            print(f"-> Monetizzazione abilitata per {video_id}")
    except Exception as e:
        print(f"[!] Monetizzazione via API non applicata per {video_id} ({e}); verifica impostazioni YPP su YouTube Studio.")


def _upload_single_video(
    youtube,
    video_path,
    title,
    description,
    tags,
    privacy="private",
    publish_at=None,
    contains_ai=True,
    lang_code=None,
    notify_subscribers=False,
    enable_monetization=True,
):
    title = _strip_angle_brackets(title)
    description = _strip_angle_brackets(description)
    clean_desc = _ensure_ai_disclosure_in_description(description) if contains_ai else description[:5000]
    resolved_lang = lang_code or _resolve_lang_code(MARKET)
    clean_tags = _format_yt_tags_500(tags, max_total_chars=490, max_count=25)

    body = {
        "snippet": {
            "title": title[:100],
            "description": clean_desc,
            "tags": clean_tags,
            "categoryId": "10",
            "defaultLanguage": resolved_lang,
            "defaultAudioLanguage": resolved_lang,
        },
        "status": {
            "privacyStatus": "private" if publish_at else privacy,
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": bool(contains_ai),
            "publishToSubscriptionsFeed": bool(notify_subscribers),
            **({"publishAt": publish_at} if publish_at else {}),
        },
    }
    def _do_upload():
        media = MediaFileUpload(video_path, mimetype="video/mp4", resumable=True)
        request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
        resp = None
        while resp is None:
            # num_retries: ritenta i chunk su errori 5xx/429 con backoff, senza ricominciare da zero.
            _, resp = request.next_chunk(num_retries=3)
        return resp

    try:
        response = _do_upload()
    except HttpError as e:
        # Fallback solo per richiesta rifiutata (400), es. campo publishToSubscriptionsFeed non accettato.
        # Su quota esaurita/5xx non si ricarica il video: si eviterebbero doppioni e spreco di quota.
        status_code = getattr(getattr(e, "resp", None), "status", None)
        if status_code != 400 or "publishToSubscriptionsFeed" not in body["status"]:
            raise
        print(f"[!] Upload rifiutato (400), riprovo senza publishToSubscriptionsFeed: {e}")
        body["status"].pop("publishToSubscriptionsFeed", None)
        response = _do_upload()

    video_id = response["id"]
    if enable_monetization:
        _enable_monetization_best_effort(youtube, video_id)
    sched_lbl = f"programmato {publish_at}" if publish_at else privacy
    print(f"-> Caricato su YouTube: https://youtu.be/{video_id} ({sched_lbl} | lang={resolved_lang} | feed_sub={notify_subscribers})")
    return video_id


def _record_youtube_ids_in_history(video_ids, song_data, channel_label, published_at=""):
    if not video_ids:
        return
    history = load_json_safe(HISTORY_FILE, [])
    if not isinstance(history, list):
        history = []
    pub_iso = published_at or datetime.now(timezone.utc).isoformat()
    matched = False
    if IDEA_ID:
        for item in history:
            if isinstance(item, dict) and item.get("id") == IDEA_ID:
                existing = item.get("youtube_video_ids", [])
                if not isinstance(existing, list):
                    existing = []
                item["youtube_video_ids"] = list(dict.fromkeys(existing + list(video_ids)))
                item["prompt_version"] = _get_prompt_version()
                item["bpm"] = song_data.get("bpm")
                item["thumbnail_hook"] = song_data.get("thumbnail_hook")
                item["yt_published_at"] = pub_iso
                matched = True
                break
    if not matched:
        history.append({
            "id": IDEA_ID or f"manual_{int(time.time())}",
            "channel": channel_label,
            "title": song_data.get("display_title", ""),
            "genre": song_data.get("style", ""),
            "status": "approved",
            "youtube_video_ids": list(video_ids),
            "prompt_version": _get_prompt_version(),
            "bpm": song_data.get("bpm"),
            "thumbnail_hook": song_data.get("thumbnail_hook"),
            "yt_published_at": pub_iso,
        })
    atomic_write_json(HISTORY_FILE, history)


def _ensure_ai_disclosure_in_description(description: str) -> str:
    desc = str(description or "").strip()
    low = desc.lower()
    if (
        "creato con ia" in low
        or "creato con ai" in low
        or "ai-generated" in low
        or "strumenti di ia" in low
        or "strumenti di intelligenza artificiale" in low
    ):
        return desc[:5000]
    note = "⚠️ Contenuto audio/visivo creato con strumenti di intelligenza artificiale (AI)."
    if not desc:
        return note[:5000]
    # Riserva sempre lo spazio per la nota: una descrizione lunga non deve mai troncarla via.
    max_desc = max(0, 5000 - len(note) - 2)
    return f"{desc[:max_desc].rstrip()}\n\n{note}"


def _select_best_playlist_id(youtube, song_data: dict, channel_label: str) -> tuple[str, str]:
    """Trova la playlist piu pertinente del canale in base a genere, mercato/lingua e titolo."""
    try:
        resp = youtube.playlists().list(part="snippet", mine=True, maxResults=50).execute()
        playlists = resp.get("items", [])
    except Exception as e:
        print(f"[!] Impossibile leggere le playlist del canale {channel_label}: {e}")
        return "", ""

    if not playlists:
        return "", ""

    haystack = " ".join([
        str(song_data.get("display_title", "")),
        str(song_data.get("youtube_title", "")),
        str(song_data.get("style", "")),
        str(song_data.get("lyrics", "")[:300]),
        str(os.environ.get("MARKET", "")),
        str(channel_label),
    ]).lower()

    best_id = ""
    best_title = ""
    best_score = 0

    for pl in playlists:
        pl_id = pl.get("id", "")
        snip = pl.get("snippet", {})
        pl_title = str(snip.get("title", "")).strip()
        pl_text = f"{pl_title} {snip.get('description', '')}".lower()
        if not pl_id or not pl_title:
            continue

        score = 0
        for tok in set(w for w in pl_title.lower().split() if len(w) >= 3):
            if tok in haystack:
                score += 3
        for kw in ("phonk", "funk", "drift", "meme", "eurodance", "dance", "techno", "traduz", "ital", "cech", "czech", "deutsch", "german", "english", "shorts"):
            if kw in pl_text and kw in haystack:
                score += 2

        if score > best_score:
            best_score = score
            best_id = pl_id
            best_title = pl_title

    if not best_id:
        first = playlists[0]
        return first.get("id", ""), first.get("snippet", {}).get("title", "")
    return best_id, best_title


def _add_video_to_best_playlist(youtube, video_id: str, song_data: dict, channel_label: str) -> str:
    pl_id, pl_title = _select_best_playlist_id(youtube, song_data, channel_label)
    if not pl_id:
        return ""
    try:
        youtube.playlistItems().insert(
            part="snippet",
            body={
                "snippet": {
                    "playlistId": pl_id,
                    "resourceId": {"kind": "youtube#video", "videoId": video_id},
                }
            },
        ).execute()
        print(f"-> Aggiunto {video_id} alla playlist '{pl_title}' ({pl_id})")
        return pl_title
    except Exception as e:
        print(f"[!] Impossibile aggiungere {video_id} alla playlist '{pl_title}': {e}")
        return ""


def _build_end_cta_block(song_data: dict, channel_label: str, is_short: bool, related_url: str = "") -> str:
    """Genera un blocco finale stile end-screen/card testuale con link correlato e invito all'iscrizione."""
    lines = []
    if related_url:
        lbl = "Ascolta il brano completo (16:9)" if is_short else "Guarda anche la clip Short"
        lines.append(f"👉 {lbl}: {related_url}")
    if "itphonk" in channel_label.lower():
        lines.append("🔥 Altri brani Phonk & Funk su ItPhonk — iscriviti per non perdere il prossimo drop!")
    else:
        lines.append("🎵 Altre tracce e versioni su spim ai project — iscriviti e lascia un commento!")
    return "\n".join(lines)


def _post_pinned_style_comment(youtube, video_id: str, song_data: dict, is_short: bool, related_url: str = ""):
    """Pubblica un commento guida/domanda sul video (con link correlato se disponibile) senza bloccare l'upload."""
    title = str(song_data.get("display_title") or "questo brano").strip()
    if is_short and related_url:
        comment_text = f"🎶 Ti piace {title}? Ascolta la versione completa qui: {related_url} — che voto gli dai da 1 a 10?"
    elif related_url:
        comment_text = f"🔥 {title} — hai già visto la clip Short qui? {related_url} Scrivi nei commenti quale traccia vuoi vedere dopo!"
    else:
        comment_text = f"🔥 {title} — che voto gli dai da 1 a 10? Scrivi nei commenti quale brano o lingua vorresti ascoltare prossimamente!"

    try:
        youtube.commentThreads().insert(
            part="snippet",
            body={
                "snippet": {
                    "videoId": video_id,
                    "topLevelComment": {
                        "snippet": {
                            "textOriginal": comment_text[:1000]
                        }
                    },
                }
            },
        ).execute()
        print(f"-> Commento guida/CTA pubblicato su {video_id}")
    except Exception as e:
        print(f"[!] Commento automatico non inserito su {video_id} ({e}); puoi fissarlo da YouTube Studio.")


def _extract_lyrics_text(full_lyrics_blob: str) -> str:
    raw = str(full_lyrics_blob or "")
    marker = "=== GEMINI LYRICS & ARRANGEMENT ==="
    if marker in raw:
        raw = raw.split(marker, 1)[1]
    return raw.strip()


def _format_mm_ss(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    mins, rem = divmod(sec, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs}:{mins:02d}:{rem:02d}"
    return f"{mins}:{rem:02d}"


def strip_parenthetical_cues(text: str) -> str:
    """Rimuove le indicazioni tra parentesi (...) dai testi/lyrics preservando linee vuote e tag [sezione]."""
    raw = str(text or "")
    if "(" not in raw:
        return raw.strip()
    out_lines = []
    for line in raw.splitlines():
        cleaned = re.sub(r"\([^()]*\)", "", line)
        for _ in range(3):
            prev = cleaned
            cleaned = re.sub(r"\([^()]*\)", "", cleaned)
            if cleaned == prev:
                break
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
        if cleaned or not line.strip():
            out_lines.append(cleaned)
    text_out = "\n".join(out_lines)
    text_out = re.sub(r"\n{3,}", "\n\n", text_out)
    return text_out.strip()


def _build_chapters_and_lyrics_block(song_data: dict, audio_path: str = "", include_lyrics: bool = True) -> str:
    """Costruisce i capitoli (sezioni con timestamp) e il testo del brano per la descrizione YouTube."""
    raw_lyrics = _extract_lyrics_text(song_data.get("lyrics", ""))
    if not raw_lyrics:
        return ""

    duration_s = 0.0
    if audio_path and os.path.exists(audio_path):
        try:
            clip = AudioFileClip(audio_path)
            try:
                duration_s = float(clip.duration or 0.0)
            finally:
                clip.close()
        except Exception:
            duration_s = 0.0

    sections = []
    for line in raw_lyrics.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]") and len(s) <= 40:
            label = s[1:-1].strip()
            if label and label not in sections:
                sections.append(label)

    parts = []
    if duration_s >= 30.0 and len(sections) >= 3:
        step = duration_s / len(sections)
        if step >= 10.0:
            chap_lines = ["⏱️ Sezioni / Capitoli:", f"0:00 {sections[0]}"]
            for idx, sec_name in enumerate(sections[1:], start=1):
                chap_lines.append(f"{_format_mm_ss(idx * step)} {sec_name}")
            parts.append("\n".join(chap_lines))

    if include_lyrics:
        clean_lyrics = strip_parenthetical_cues(raw_lyrics)
        if clean_lyrics:
            parts.append(f"🎤 Testo / Lyrics:\n{clean_lyrics}")

    return "\n\n".join(parts).strip()


def phase_6_upload_youtube(created_videos, song_data, thumbnails=None, privacy="private", audio_path=""):
    print("\n=== PHASE 6: Upload Automatico su YouTube ===")
    if not created_videos:
        return

    is_itphonk = ARTIST_NAME.strip().lower() == "itphonk"
    youtube, channel_label = _get_youtube_service(is_itphonk)
    if not youtube:
        return

    print(f"-> Canale selezionato automaticamente: {channel_label}")
    tags = song_data.get("hashtags", [])
    short_tags_str = " ".join(f"#{t}" for t in tags[:4])
    base_desc = song_data["youtube_description"].strip()
    has_hashtags = "#" in base_desc
    tz = smart_scheduler.resolve_timezone(MARKET)
    yt_sched = smart_scheduler.analyze_youtube_channel_schedule(youtube, tz)
    best_hour = yt_sched["best_hour"]
    best_days = yt_sched["best_weekdays"]
    booked_yt = yt_sched["booked_datetimes"]
    if booked_yt:
        print(f"-> Rilevati {len(booked_yt)} video gia programmati nel backlog YouTube {channel_label}.")

    yt_long_utc, yt_long_lbl = smart_scheduler.compute_best_schedule(
        "youtube",
        artist=channel_label,
        market=MARKET,
        preferred_local_hour=best_hour,
        preferred_weekdays=best_days,
        booked_datetimes_utc=booked_yt,
    )
    yt_long_dt = datetime.fromisoformat(yt_long_utc.replace("Z", "+00:00"))
    yt_short_dt = yt_long_dt + timedelta(minutes=30)
    yt_short_utc = yt_short_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    day_names = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"]
    s_loc = yt_short_dt.astimezone(tz)
    yt_short_lbl = f"{day_names[s_loc.weekday()]} {s_loc.strftime('%d/%m %H:%M %Z')}"
    print(f"-> Programmazione ottimale calcolata: Video 16:9 {yt_long_lbl} | Short 18s {yt_short_lbl}")

    with open(os.path.join(OUTPUT_DIR, "schedule_info.json"), "w", encoding="utf-8") as sf:
        json.dump({
            "market": MARKET,
            "artist": channel_label,
            "youtube_publish_at": yt_long_utc,
            "youtube_publish_label": yt_long_lbl,
            "short_publish_at": yt_short_utc,
            "short_publish_label": yt_short_lbl,
        }, sf, indent=2, ensure_ascii=False)

    uploaded_links = []
    uploaded_video_ids = []
    uploaded_entries = []

    for video_path in created_videos:
        is_short = "9x16" in video_path
        if is_short:
            title = f"{song_data['display_title']} ({song_data['style']}) #Shorts"
            suffix = "" if "#shorts" in base_desc.lower() else ("\n\n#Shorts" if has_hashtags else f"\n\n#Shorts {short_tags_str}")
            desc = f"{base_desc}{suffix}"
            sched_utc, sched_lbl = yt_short_utc, yt_short_lbl
        else:
            title = song_data["youtube_title"]
            desc = base_desc if has_hashtags else f"{base_desc}\n\n{short_tags_str}"
            extra_block = _build_chapters_and_lyrics_block(song_data, audio_path=audio_path, include_lyrics=True)
            if extra_block:
                room = 4600 - len(desc) - 2  # riserva spazio per cross-link CTA + AI disclosure
                if room > 120:
                    desc = f"{desc}\n\n{extra_block[:room]}".strip()
            sched_utc, sched_lbl = yt_long_utc, yt_long_lbl

        try:
            video_id = _upload_single_video(
                youtube, video_path, title, desc, tags,
                privacy=privacy, publish_at=sched_utc, contains_ai=True,
                lang_code=_resolve_lang_code(MARKET),
                notify_subscribers=False,
                enable_monetization=True,
            )
            uploaded_video_ids.append(video_id)
            pl_assigned = _add_video_to_best_playlist(youtube, video_id, song_data, channel_label)
            pl_suffix = f" | 📂 {pl_assigned}" if pl_assigned else ""
            if is_short:
                url_watch = f"https://youtube.com/shorts/{video_id}"
                uploaded_links.append(f"📱 Short ({channel_label} • ⏰ {sched_lbl}{pl_suffix}): {url_watch}")
            else:
                url_watch = f"https://youtu.be/{video_id}"
                if thumbnails and thumbnails.get("16x9") and os.path.exists(thumbnails["16x9"]):
                    try:
                        youtube.thumbnails().set(
                            videoId=video_id,
                            media_body=MediaFileUpload(thumbnails["16x9"], mimetype="image/jpeg"),
                        ).execute()
                        print(f"-> Miniatura 16:9 caricata su YouTube per {video_id}")
                    except Exception as te:
                        print(f"[!] Miniatura non caricata (verifica telefonica canale richiesta): {te}")

                uploaded_links.append(f"📺 Video ({channel_label} • ⏰ {sched_lbl}{pl_suffix}): {url_watch}")
            uploaded_entries.append({
                "video_id": video_id,
                "is_short": is_short,
                "url": url_watch,
                "title": _strip_angle_brackets(title),
                "description": _ensure_ai_disclosure_in_description(_strip_angle_brackets(desc)),
                "tags": tags,
            })
        except Exception as e:
            print(f"[!] Errore upload YouTube su {channel_label} per {video_path}: {e}")

    if len(uploaded_entries) >= 2:
        long_entry = next((e for e in uploaded_entries if not e["is_short"]), None)
        short_entry = next((e for e in uploaded_entries if e["is_short"]), None)
        if long_entry and short_entry:
            pairs = [
                (short_entry, long_entry["url"]),
                (long_entry, short_entry["url"]),
            ]
            for entry, peer_url in pairs:
                cta_block = _build_end_cta_block(song_data, channel_label, entry["is_short"], related_url=peer_url)
                updated_desc = _ensure_ai_disclosure_in_description(f"{entry['description']}\n\n{cta_block}")
                try:
                    youtube.videos().update(
                        part="snippet",
                        body={
                            "id": entry["video_id"],
                            "snippet": {
                                "title": entry["title"][:100],
                                "description": updated_desc,
                                "tags": _format_yt_tags_500(entry["tags"], max_total_chars=490, max_count=25),
                                "categoryId": "10",
                                "defaultLanguage": _resolve_lang_code(MARKET),
                                "defaultAudioLanguage": _resolve_lang_code(MARKET),
                            },
                        },
                    ).execute()
                    print(f"-> Cross-link end-CTA aggiunto alla descrizione di {entry['video_id']}")
                except Exception as ue:
                    print(f"[!] Cross-link descrizione non applicato su {entry['video_id']}: {ue}")

    for entry in uploaded_entries:
        peer_url = ""
        if len(uploaded_entries) >= 2:
            other = next((e for e in uploaded_entries if e["video_id"] != entry["video_id"]), None)
            if other:
                peer_url = other["url"]
        _post_pinned_style_comment(youtube, entry["video_id"], song_data, entry["is_short"], related_url=peer_url)

    if uploaded_links:
        links_path = os.path.join(OUTPUT_DIR, "youtube_links.txt")
        with open(links_path, "w", encoding="utf-8") as f:
            f.write("\n".join(uploaded_links) + "\n")
    _record_youtube_ids_in_history(uploaded_video_ids, song_data, channel_label, published_at=yt_long_utc)


# ============================================================
# WORKFLOW AGENT ORCHESTRATOR
# ============================================================
def run_creative_agent(theme, genre):
    if not theme:
        raise ValueError("USER_PROMPT_INPUT è vuoto.")

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    song_data = phase_1_generate_song(theme, genre, OUTPUT_DIR)
    image_prompt = phase_2_cover_art_prompt(song_data, OUTPUT_DIR)
    image_path = phase_3_generate_cover(image_prompt, song_data["slug"], OUTPUT_DIR)
    audio_path = phase_4_generate_music_lyria(song_data, OUTPUT_DIR)

    genre_low = genre.lower()
    if "phonk" in genre_low:
        phase_4b_create_phonk_variants(audio_path, song_data["slug"], OUTPUT_DIR)
    elif any(k in genre_low for k in ("techno", "dance", "edm", "eurodance", "glitchcore", "hardstyle")):
        phase_4b_create_dance_variants(audio_path, song_data["slug"], OUTPUT_DIR)

    created_videos = phase_5_create_promo_videos(image_path, audio_path, song_data, OUTPUT_DIR)
    thumbnails = phase_5b_create_thumbnails(image_path, song_data, OUTPUT_DIR)
    bonus_pack = {}
    if audio_path and avv.ENABLE_BONUS_VARIANTS:
        try:
            bonus_pack = avv.generate_bonus_video_pack(
                audio_path, image_path, thumbnails, song_data, genre, OUTPUT_DIR
            )
        except Exception as bp_err:
            print(f"[!] Errore generazione Bonus Variants Pack (non bloccante): {bp_err}")

    phase_6_upload_youtube(created_videos, song_data, thumbnails=thumbnails, privacy="private", audio_path=audio_path)

    _USAGE.log_and_persist()
    print("\n✨ [COMPLETATO] Tutto salvato in output/!")


if __name__ == "__main__":
    run_creative_agent(USER_PROMPT_INPUT, USER_GENRE_INPUT)
