import io
import os
import re
import subprocess
import numpy as np
import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter
from moviepy import AudioFileClip, VideoClip
from google import genai
from google.genai import types

# ============================================================
# CONFIGURAZIONE DA VARIABILI D'AMBIENTE (GITHUB ACTIONS)
# ============================================================
API_KEY = os.environ.get("GOOGLE_API_KEY")
if not API_KEY:
    raise ValueError("Manca la variabile d'ambiente GOOGLE_API_KEY.")

#client = genai.Client(api_key=API_KEY)
client = genai.Client(api_key=API_KEY, http_options={"api_version": "v1beta"})

TEXT_MODEL = "gemini-3.8-flash"
IMAGE_MODEL = "gemini-3.1-flash-lite-image"
MUSIC_MODEL = "lyria-3.5"

USER_PROMPT_INPUT = os.environ.get("USER_PROMPT_INPUT", "").strip()
USER_GENRE_INPUT = os.environ.get("USER_GENRE_INPUT", "Phonk").strip()
MARKET = os.environ.get("MARKET", "Italian").strip()
OUTPUT_DIR = "output"

# ============================================================
# SYSTEM PROMPTS
# ============================================================
SYSTEM_PROMPT_SONGWRITER = f"""
You are an Elite AI Songwriter and Gemini Music Director specializing in creating viral music concepts and generating complete song compositions directly using Gemini's capabilities.

IMPORTANT: All production notes and descriptions MUST be written in English.

Advanced virality guidelines:
- Rapid Hook (3-5 seconds): the Intro must contain an unusual audio element, a verbal hook or a bizarre drop.
- Aesthetic/Semantic Contrast: pair silly/frustrating lyrics with epic, professional production.
- Memeable Sections (UGC-Friendly): insert Break + Drop for creator transitions.
- POV Identification: first person, relatable micro-experiences with a humorous twist.

You MUST output EXACTLY two blocks:

=== GEMINI MUSIC SPECIFICATIONS ===
Detailed musical description for Lyria Audio generation (tempo, instruments, progression, vocal style).

=== GEMINI LYRICS & ARRANGEMENT ===
<song_details>
[Title: ...]
[Genre: ...]
[Tempo: ... BPM]
[Key: ...]
[Time Signature: ...]
[Duration: ...]
[Mood: ...]
[Concept: ...]
[Drums: ...]
[Bass: ...]
[Synth: ...]
[Vocal: ...]
[Production: ...]
</song_details>

[Intro: description]
"Lyrics"

[Chorus: description]
"Lyrics"

[Verse 1: description]
"Lyrics"

[Pre-Chorus: description]
"Lyrics"

[Chorus: description]
"Lyrics"

[Verse 2: description]
"Lyrics"

[Bridge: description]
"Lyrics"

[Chorus: description]
"Lyrics"

[Outro: description]
"Lyrics"

Then the full song structure with vocals and cues. You must set the lyrics in the language/dialect of {MARKET}.
"""

SYSTEM_PROMPT_COVER_ART = """
You are an Elite AI Art Director specializing in viral album cover art.
Given the song details, produce ONE single, detailed image-generation prompt in English
for an ultra-high-resolution 3000x3000px album cover.

Requirements:
- Cinematic, satirical, memesque, extremely modern, high contrast, vivid colors.
- Designed for extreme details at 3000x3000px resolution suitable for Spotify and Apple Music distribution.
- The prompt MUST explicitly state: "no text inside the image" and "3000x3000px resolution".
- Return ONLY the final image prompt. No commentary, no markdown.
"""


# ============================================================
# PHASE 1 — SONG GENERATION (Music & Lyrics)
# ============================================================
def phase_1_generate_song(theme, genre, destination_folder):
    print("\n=== PHASE 1: Songwriting & Generazione Struttura Audio ===")
    prompt = f"Write a full viral song package based on the following theme. Musical style: {genre}.\n\nTheme: {theme}"
    resp = client.models.generate_content(
        model=TEXT_MODEL,
        contents=prompt,
        config={"system_instruction": SYSTEM_PROMPT_SONGWRITER},
    )
    out = resp.text
    print(out)

    song_title = "viral_song"
    m = re.search(r"\[Title:\s*(.*?)\]", out, re.IGNORECASE)
    if m:
        raw = re.sub(r"[^a-zA-Z0-9_\s-]", "", m.group(1).strip())
        song_title = raw.replace(" ", "_").lower()
    print(f"-> Titolo identificato per i file: {song_title}")

    path_details = os.path.join(destination_folder, f"{song_title}_gemini_composition.txt")
    with open(path_details, "w", encoding="utf-8") as f:
        f.write(out)
    print(f"-> Pacchetto canzone salvato in: {path_details}")
    return {"title": song_title, "style": genre, "lyrics": out}


# ============================================================
# PHASE 2 — COVER ART PROMPT
# ============================================================
def phase_2_cover_art_prompt(song_data, destination_folder):
    print("\n=== PHASE 2: Creazione Prompt per Copertina ===")
    prompt = (
        f"Create the best possible image-generation prompt for a 1:1 square album cover "
        f"(target 3000x3000px). Genre: {song_data['style']}. Title: {song_data['title']}\n"
        f"Lyrics:\n{song_data['lyrics'][:1500]}"
    )
    resp = client.models.generate_content(
        model=TEXT_MODEL,
        contents=prompt,
        config={"system_instruction": SYSTEM_PROMPT_COVER_ART},
    )
    image_prompt = resp.text.strip()
    print(f"Prompt Generato:\n{image_prompt}\n")

    path = os.path.join(destination_folder, f"{song_data['title']}_image_prompt.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(image_prompt)
    return image_prompt


# ============================================================
# PHASE 3 — IMAGEN RENDER (3000x3000px)
# ============================================================
def phase_3_generate_cover(image_prompt, song_title, destination_folder):
    print("\n=== PHASE 3: Generazione Copertina (3000x3000px) ===")
    try:
        image_result = client.models.generate_content(
            model=IMAGE_MODEL,
            contents=f"Generate a high-fidelity image in high resolution of 3000x3000px matching this description: {image_prompt}",
        )
        image_bytes = None
        if image_result.candidates and image_result.candidates[0].content.parts:
            for part in image_result.candidates[0].content.parts:
                if part.inline_data:
                    image_bytes = part.inline_data.data
                    break

        if image_bytes:
            image = Image.open(io.BytesIO(image_bytes))
            if image.mode != "RGB":
                image = image.convert("RGB")
            if image.size != (3000, 3000):
                print("-> Ridimensionamento immagine a 3000x3000px...")
                image = image.resize((3000, 3000), Image.Resampling.LANCZOS)

            path_cover = os.path.join(destination_folder, f"{song_title}_cover.jpg")
            image.save(path_cover, "JPEG", quality=95)
            print(f"-> Copertina High-Res salvata in: {path_cover}")
            return path_cover
        else:
            print("[!] Nessuna immagine restituita dal modello.")
    except Exception as e:
        print(f"[!] Errore rendering copertina: {e}")
    return None

# ============================================================
# PHASE 4 — GENERAZIONE MUSICA CON LYRIA (EXPORT WAV 24-BIT)
# ============================================================
def phase_4_generate_music_lyria(song_data, destination_folder):
    print(f"\n=== PHASE 4: Generazione Musica con Lyria ({MUSIC_MODEL}) ===")
    lyria_prompt = (
        f"Generate a full viral {song_data['style']} song following these exact musical specifications and lyrics:\n\n"
        f"{song_data['lyrics']}"
    )

    try:
        resp = client.models.generate_content(
            model=MUSIC_MODEL,
            contents=lyria_prompt,
            config=types.GenerateContentConfig(
                response_modalities=["AUDIO", "TEXT"],
            ),
        )

        audio_bytes = None
        mime_type = "audio/wav"
        if resp.candidates and resp.candidates[0].content.parts:
            for part in resp.candidates[0].content.parts:
                if part.inline_data and part.inline_data.mime_type.startswith("audio/"):
                    audio_bytes = part.inline_data.data
                    mime_type = part.inline_data.mime_type
                    break

        if not audio_bytes:
            print("[!] Nessun file audio restituito da Lyria.")
            return None

        ext = "wav" if "wav" in mime_type else "mp3"
        temp_raw_path = os.path.join(destination_folder, f"{song_data['title']}_temp_raw.{ext}")
        with open(temp_raw_path, "wb") as f:
            f.write(audio_bytes)
        print(f"-> Sorgente Lyria ricevuta ({mime_type})")

                # Standardizza in WAV 24-bit / 44.1 kHz Stereo (standard DistroKid/Spotify)
        wav_path = os.path.join(destination_folder, f"{song_data['title']}_studio_24bit.wav")
        subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(), "-y",
                "-i", temp_raw_path,
                "-vn",
                "-ar", "44100",
                "-ac", "2",
                "-c:a", "pcm_s24le",
                wav_path,
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.remove(temp_raw_path)
        print(f"-> Audio WAV 24-bit salvato in: {wav_path}")

        return wav_path
    except Exception as e:
        print(f"[!] Errore generazione musica con Lyria: {e}")
    return None

# ============================================================
# PHASE 4B — VARIANTI PHONK (FUNK, SLOWED, REVERB, ULTRA SLOWED)
# ============================================================
def phase_4b_create_phonk_variants(wav_path, song_title, destination_folder):
    print("\n=== PHASE 4B: Generazione Varianti Phonk (WAV 24-bit) ===")
    if not wav_path or not os.path.exists(wav_path):
        print("[!] Traccia WAV principale mancante. Salto le varianti.")
        return []

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    variants = {
        "funk": "asetrate=44100*1.06,aresample=44100,equalizer=f=75:t=q:w=1:g=4.5,acompressor=threshold=-12dB:ratio=3:attack=5:release=80",
        "slowed": "asetrate=44100*0.85,aresample=44100",
        "reverb": "aecho=0.8:0.88:40|65:0.35|0.25",
        "ultra_slowed": "asetrate=44100*0.72,aresample=44100,aecho=0.8:0.88:50:0.3",
    }

    created = []
    for name, af_filter in variants.items():
        out_path = os.path.join(destination_folder, f"{song_title}_{name}_24bit.wav")
        try:
            subprocess.run(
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
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            print(f"-> Variante '{name}' salvata in: {out_path}")
            created.append(out_path)
        except Exception as e:
            print(f"[!] Errore generazione variante '{name}': {e}")

    return created

# ============================================================
# PHASE 5 — MUSIC VISUALIZER VIDEO (TIKTOK 9:16 + YOUTUBE 16:9)
# ============================================================
def _analyze_audio_for_visualizer(audio_clip, fps=60, num_bars=28):
    """Pre-calcola l'energia dei bassi (per vibrazione/zoom) e le barre FFT per ogni frame."""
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

    # Normalizza tra 0 e 1 usando il 98° percentile (evita che un singolo picco schiacci tutto)
    bass_max = np.percentile(bass_env, 98) or 1.0
    bass_env = np.clip(bass_env / bass_max, 0.0, 1.0)

    bars_max = np.percentile(bars_env, 98) or 1.0
    bars_env = np.clip(bars_env / bars_max, 0.0, 1.0)

    # Smoothing leggero per movimento fluido
    for i in range(1, n_frames):
        bass_env[i] = 0.65 * bass_env[i] + 0.35 * bass_env[i - 1]
        bars_env[i] = 0.60 * bars_env[i] + 0.40 * bars_env[i - 1]

    return bass_env, bars_env

def _render_visualizer_video(image_path, audio_clip, bass_env, bars_env, output_path, size, fps=30):
    width, height = size
    is_vertical = height > width

    # Prepara sfondo sfocato e scurito in alta qualità
    orig = Image.open(image_path).convert("RGB")
    bg_scale = max(width / orig.width, height / orig.height)
    bg_w, bg_h = int(orig.width * bg_scale), int(orig.height * bg_scale)
    bg = orig.resize((bg_w, bg_h), Image.Resampling.LANCZOS)
    left = (bg_w - width) // 2
    top = (bg_h - height) // 2
    bg = bg.crop((left, top, left + width, top + height))
    bg = bg.filter(ImageFilter.GaussianBlur(radius=32))
    bg = ImageEnhance.Brightness(bg).enhance(0.38)

    # Dimensione base copertina centrale
    base_cover_size = int(width * 0.72) if is_vertical else int(height * 0.56)
    cover_base = orig.resize((base_cover_size, base_cover_size), Image.Resampling.LANCZOS)

    cover_center_x = width // 2
    cover_center_y = int(height * 0.42) if is_vertical else int(height * 0.43)

    # Posizione barre visualizer sotto la copertina
    num_bars = bars_env.shape[1]
    vis_width = int(width * 0.76) if is_vertical else int(width * 0.52)
    vis_start_x = (width - vis_width) // 2
    vis_base_y = cover_center_y + (base_cover_size // 2) + (180 if is_vertical else 130)
    max_bar_h = 160 if is_vertical else 110
    bar_slot = vis_width / num_bars
    bar_w = max(4, int(bar_slot * 0.62))

    n_frames = len(bass_env)

    def make_frame(t):
        idx = min(int(t * fps), n_frames - 1)
        bass = float(bass_env[idx])
        bars = bars_env[idx]

        frame = bg.copy()

        # 1. Zoom + vibrazione a ritmo dei bassi (LANCZOS per massima nitidezza)
        scale = 1.0 + 0.08 * bass
        cur_size = int(base_cover_size * scale)
        cov = cover_base.resize((cur_size, cur_size), Image.Resampling.LANCZOS)

        shake_amp = 10.0 * max(0.0, bass - 0.35)
        dx = int(np.sin(idx * 2.3) * shake_amp)
        dy = int(np.cos(idx * 3.1) * shake_amp)

        paste_x = cover_center_x - (cur_size // 2) + dx
        paste_y = cover_center_y - (cur_size // 2) + dy
        frame.paste(cov, (paste_x, paste_y))

        # 2. Barre audio visualizer
        draw = ImageDraw.Draw(frame)
        for b in range(num_bars):
            bh = max(6, int(bars[b] * max_bar_h))
            x0 = int(vis_start_x + b * bar_slot)
            x1 = x0 + bar_w
            y0 = vis_base_y - bh
            y1 = vis_base_y
            draw.rounded_rectangle([x0, y0, x1, y1], radius=bar_w // 2, fill=(255, 255, 255))

        return np.array(frame)

    video_clip = VideoClip(make_frame, duration=audio_clip.duration).with_audio(audio_clip)
    try:
        video_clip.write_videofile(
            output_path,
            fps=fps,
            codec="libx264",
            audio_codec="aac",
            audio_bitrate="320k",
            preset="slow",
            ffmpeg_params=["-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
            temp_audiofile=f"temp-audio-{width}x{height}.m4a",
            remove_temp=True,
        )
        print(f"-> Video visualizer HQ salvato in: {output_path}")
    finally:
        video_clip.close()


def phase_5_create_promo_videos(image_path, audio_path, song_title, destination_folder):
    print("\n=== PHASE 5: Creazione Video Music Visualizer HQ (TikTok 9:16 + YouTube 16:9) ===")
    if not image_path or not audio_path:
        print("[!] File immagine o traccia audio mancanti. Salto la generazione dei video.")
        return []

    audio_clip = None
    created_videos = []
    fps = 48
    try:
        audio_clip = AudioFileClip(audio_path)
        print("-> Analisi ritmo e spettro audio...")
        bass_env, bars_env = _analyze_audio_for_visualizer(audio_clip, fps=fps)

        tiktok_path = os.path.join(destination_folder, f"{song_title}_tiktok_9x16.mp4")
        print("-> Rendering video TikTok/Shorts HQ (1080x1920 @ 30fps)...")
        _render_visualizer_video(
            image_path, audio_clip, bass_env, bars_env, tiktok_path, size=(1080, 1920), fps=fps
        )
        created_videos.append(tiktok_path)

        youtube_path = os.path.join(destination_folder, f"{song_title}_youtube_16x9.mp4")
        print("-> Rendering video YouTube HQ (1920x1080 @ 30fps)...")
        _render_visualizer_video(
            image_path, audio_clip, bass_env, bars_env, youtube_path, size=(1920, 1080), fps=fps
        )
        created_videos.append(youtube_path)

        return created_videos
    except Exception as e:
        print(f"[!] Errore durante la creazione dei video visualizer: {e}")
    finally:
        if audio_clip is not None:
            audio_clip.close()
    return created_videos
    
# ============================================================
# WORKFLOW AGENT ORCHESTRATOR
# ============================================================
def run_creative_agent(theme, genre):
    if not theme:
        raise ValueError("USER_PROMPT_INPUT è vuoto.")

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    song_data = phase_1_generate_song(theme, genre, OUTPUT_DIR)
    image_prompt = phase_2_cover_art_prompt(song_data, OUTPUT_DIR)
    image_path = phase_3_generate_cover(image_prompt, song_data["title"], OUTPUT_DIR)
    audio_path = phase_4_generate_music_lyria(song_data, OUTPUT_DIR)

    if audio_path and "phonk" in genre.lower():
        phase_4b_create_phonk_variants(audio_path, song_data["title"], OUTPUT_DIR)

    phase_5_create_promo_videos(image_path, audio_path, song_data["title"], OUTPUT_DIR)

    print("\n✨ [COMPLETATO] Tutto salvato in output/!")


if __name__ == "__main__":
    run_creative_agent(USER_PROMPT_INPUT, USER_GENRE_INPUT)
