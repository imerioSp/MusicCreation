import io
import os
import re
import numpy as np
import soundfile as sf
import pyloudnorm as pyln
from PIL import Image
from google import genai
from pedalboard import (
    Pedalboard,
    Compressor,
    HighpassFilter,
    HighShelfFilter,
    PeakFilter,
    LowShelfFilter,
    Limiter,
    Gain,
)
from moviepy import AudioFileClip, ImageClip

# ============================================================
# CONFIGURAZIONE DA VARIABILI D'AMBIENTE (GITHUB ACTIONS)
# ============================================================
API_KEY = os.environ.get("GOOGLE_API_KEY")
if not API_KEY:
    raise ValueError("Manca la variabile d'ambiente GOOGLE_API_KEY.")

client = genai.Client(api_key=API_KEY)

TEXT_MODEL = "gemini-3.8-flash"
IMAGE_MODEL = "gemini-3.1-flash-lite-image"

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
Detailed musical description for Gemini Audio generation (tempo, instruments, progression, vocal style).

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
# PHASE 4 — AUDIO MASTERING & DSP (PHONK vs GENERICO)
# ============================================================
def enhance_audio_and_save(audio_array, sample_rate, song_title, destination_folder, suffix="", is_phonk=False):
    raw_filename = f"{song_title}_audio_raw.wav" if not suffix else f"{song_title}_{suffix}_audio_raw.wav"
    master_filename = (
        f"{song_title}_audio_professional_master.wav"
        if not suffix
        else f"{song_title}_{suffix}_audio_professional_master.wav"
    )

    raw_path = os.path.join(destination_folder, raw_filename)
    audio_path = os.path.join(destination_folder, master_filename)

    try:
        sf.write(raw_path, audio_array, sample_rate, subtype="PCM_16")
        print(f"-> Audio grezzo salvato in: {raw_path}")
    except Exception as e:
        print(f"[!] Errore salvataggio audio grezzo: {e}")

    try:
        mode_label = "Phonk/Funk DSP" if is_phonk else "Generic Master DSP"
        print(f"-> Elaborazione {mode_label} a 24-bit PCM {f'({suffix})' if suffix else ''}...")
        # Pedalboard lavora in formato (canali, campioni)
        audio_float = audio_array.astype(np.float32).T

        if is_phonk:
            pre_board = Pedalboard([
                HighpassFilter(cutoff_frequency_hz=30.0),
                LowShelfFilter(cutoff_frequency_hz=120.0, gain_db=2.0),
                PeakFilter(cutoff_frequency_hz=2500.0, gain_db=2.5, q=1.0),
                HighShelfFilter(cutoff_frequency_hz=6500.0, gain_db=1.5),
                Compressor(threshold_db=-14.0, ratio=2.5, attack_ms=10.0, release_ms=150.0),
            ])
        else:
            pre_board = Pedalboard([
                HighpassFilter(cutoff_frequency_hz=35.0),
                HighShelfFilter(cutoff_frequency_hz=8000.0, gain_db=1.0),
                Compressor(threshold_db=-16.0, ratio=2.0, attack_ms=15.0, release_ms=180.0),
            ])

        audio_processato = pre_board(audio_float, sample_rate)

        # pyloudnorm lavora in formato (campioni, canali)
        meter = pyln.Meter(sample_rate)
        lufs_attuali = meter.integrated_loudness(audio_processato.T)
        target_lufs = -12.0
        differenza_gain = target_lufs - lufs_attuali if np.isfinite(lufs_attuali) else 0.0
        differenza_gain = float(np.clip(differenza_gain, -12.0, 12.0))

        post_board = Pedalboard([
            Gain(gain_db=differenza_gain),
            Limiter(threshold_db=-1.0),
        ])
        mastered_audio = post_board(audio_processato, sample_rate).T

        sf.write(audio_path, mastered_audio, sample_rate, subtype="PCM_24")
        print(f"-> Audio Mastered salvato in: {audio_path} (LUFS iniziali: {lufs_attuali:.2f})")
        return audio_path
    except Exception as e:
        print(f"[!] Errore nel mastering DSP: {e}")
    return None


def generate_synthetic_phonk_audio(song_data, destination_folder, suffix=""):
    print(f"\n=== PHASE 4: Generazione Sintesi Audio Phonk/Funk {f'({suffix})' if suffix else ''} ===")
    try:
        sample_rate = 44100
        duration = 10.0

        speed_factor = 1.0
        pitch_factor = 1.0
        is_funk = False

        if suffix.lower() == "slowed_and_reverb":
            speed_factor = 0.85
            pitch_factor = 0.85
        elif suffix.lower() == "ultra_slowed":
            speed_factor = 0.70
            pitch_factor = 0.70
        elif suffix.lower() == "funk":
            is_funk = True

        adj_duration = duration / speed_factor
        t = np.linspace(0, adj_duration, int(sample_rate * adj_duration), False)

        # Sintesi Sub-basso FM
        carrier_freq = 65.0 if is_funk else 55.0 * pitch_factor
        modulator_freq = carrier_freq * 2
        mod_index = 4.0 * np.exp(-t * (0.4 * speed_factor))
        modulator = np.sin(2 * np.pi * modulator_freq * t) * mod_index
        synth_bass = np.sin(2 * np.pi * carrier_freq * t + modulator)

        # Cowbell Lead
        base_melody_notes = [587.33, 659.25, 783.99, 880.00]
        melody_notes = [n * pitch_factor for n in base_melody_notes]
        melody = np.zeros_like(t)
        step = int(sample_rate * (0.4 / speed_factor))
        for i in range(0, len(t), step):
            freq = melody_notes[(i // step) % len(melody_notes)]
            t_seg = t[i : i + step] - t[i]
            bell_envelope = np.exp(-15.0 * t_seg * speed_factor)
            bell_sound = (
                np.sin(2 * np.pi * freq * t_seg) + 0.5 * np.sin(2 * np.pi * freq * 1.51 * t_seg)
            ) * bell_envelope
            melody[i : i + step] = bell_sound

        # Ritmo Kick
        kick = np.zeros_like(t)
        bpm = 135 if is_funk else 130 * speed_factor
        kick_interval = int(sample_rate * (60.0 / bpm))
        for i in range(0, len(t), kick_interval):
            t_seg = t[i : i + kick_interval] - t[i]
            kick_pitch = (140.0 * np.exp(-35 * t_seg) + 48.0) * pitch_factor
            kick_env = np.exp(-7 * t_seg)
            kick[i : i + kick_interval] = np.sin(2 * np.pi * kick_pitch * t_seg) * kick_env

        left_channel = (synth_bass * 0.45) + (melody * 0.25) + (kick * 0.35)
        right_channel = (synth_bass * 0.45) + (np.roll(melody, int(800 / speed_factor)) * 0.25) + (kick * 0.35)

        if "reverb" in suffix.lower():
            echo_delay = int(sample_rate * 0.25)
            echo_left = np.zeros_like(left_channel)
            echo_right = np.zeros_like(right_channel)
            echo_left[echo_delay:] = left_channel[:-echo_delay] * 0.35
            echo_right[echo_delay:] = right_channel[:-echo_delay] * 0.35
            left_channel += echo_left
            right_channel += echo_right

        stereo_signal = np.clip(np.vstack((left_channel, right_channel)).T, -1.0, 1.0)
        return enhance_audio_and_save(
            stereo_signal, sample_rate, song_data["title"], destination_folder, suffix=suffix, is_phonk=True
        )
    except Exception as e:
        print(f"[!] Fallimento generazione sintesi audio ({suffix}): {e}")
    return None


def generate_synthetic_generic_audio(song_data, destination_folder):
    print("\n=== PHASE 4: Generazione Audio Generico (Non-Phonk) ===")
    try:
        sample_rate = 44100
        duration = 10.0
        t = np.linspace(0, duration, int(sample_rate * duration), False)

        # Base Dance/EDM generica a 128 BPM
        bpm = 128
        kick = np.zeros_like(t)
        kick_interval = int(sample_rate * (60.0 / bpm))
        for i in range(0, len(t), kick_interval):
            t_seg = t[i : i + kick_interval] - t[i]
            kick_pitch = 120.0 * np.exp(-30 * t_seg) + 50.0
            kick[i : i + kick_interval] = np.sin(2 * np.pi * kick_pitch * t_seg) * np.exp(-8 * t_seg)

        # Pad armonico leggero
        pad = (
            np.sin(2 * np.pi * 220.0 * t) * 0.20
            + np.sin(2 * np.pi * 277.18 * t) * 0.15
            + np.sin(2 * np.pi * 329.63 * t) * 0.15
        )

        left_channel = (kick * 0.45) + pad
        right_channel = (kick * 0.45) + np.roll(pad, 400)

        stereo_signal = np.clip(np.vstack((left_channel, right_channel)).T, -1.0, 1.0)
        return enhance_audio_and_save(
            stereo_signal, sample_rate, song_data["title"], destination_folder, is_phonk=False
        )
    except Exception as e:
        print(f"[!] Fallimento generazione audio generico: {e}")
    return None


# ============================================================
# PHASE 5 — PROMOTIONAL VIDEO CREATION (MoviePy 2.x)
# ============================================================
def phase_5_create_promo_video(image_path, audio_path, song_title, destination_folder):
    print("\n=== PHASE 5: Creazione Video Promozionale TikTok/YouTube ===")
    if not image_path or not audio_path:
        print("[!] File immagine o traccia audio mancanti. Salto la generazione del video.")
        return None

    video_path = os.path.join(destination_folder, f"{song_title}_promo.mp4")
    audio_clip = None
    image_clip = None
    video_clip = None
    try:
        audio_clip = AudioFileClip(audio_path)
        image_clip = ImageClip(image_path).with_duration(audio_clip.duration)
        video_clip = image_clip.with_audio(audio_clip)

        video_clip.write_videofile(
            video_path,
            fps=24,
            codec="libx264",
            audio_codec="aac",
            temp_audiofile="temp-audio.m4a",
            remove_temp=True,
        )
        print(f"-> Video promozionale creato con successo: {video_path}")
        return video_path
    except Exception as e:
        print(f"[!] Errore durante il montaggio video con MoviePy: {e}")
    finally:
        for clip in (video_clip, image_clip, audio_clip):
            if clip is not None:
                clip.close()
    return None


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

    if "phonk" in genre.lower():
        print("\n[Info] Phonk rilevato: genero traccia Phonk principale + varianti extra...")
        audio_path = generate_synthetic_phonk_audio(song_data, OUTPUT_DIR)
        generate_synthetic_phonk_audio(song_data, OUTPUT_DIR, suffix="funk")
        generate_synthetic_phonk_audio(song_data, OUTPUT_DIR, suffix="ultra_slowed")
        generate_synthetic_phonk_audio(song_data, OUTPUT_DIR, suffix="slowed_and_reverb")
    else:
        print("\n[Info] Genere non-Phonk: genero traccia con enhancement generico...")
        audio_path = generate_synthetic_generic_audio(song_data, OUTPUT_DIR)

   # phase_5_create_promo_video(image_path, audio_path, song_data["title"], OUTPUT_DIR)

    print("\n✨ [COMPLETATO] Tutto generato in output/!")


if __name__ == "__main__":
    run_creative_agent(USER_PROMPT_INPUT, USER_GENRE_INPUT)
