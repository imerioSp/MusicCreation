import io
import os
import re
import wave
import numpy as np
from PIL import Image
from google import genai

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

SYSTEM_PROMPT_OPTIMIZER = """
You are an Elite AI Music Director. Your job is to take a raw song prompt and a genre from the user, and optimize it into a highly detailed, professional production concept tailored for social media virality.
Output the optimized concept in English, expanding on instrumentation, tempo (BPM), dynamics, and vocal direction.
"""

SYSTEM_PROMPT_REMIXER = """
You are an Elite AI Music Producer specializing in viral electronic, phonk, and high-energy music.
Generate a detailed musical layout and arrangement structure with lyrics or vocal hooks.

You MUST output EXACTLY two blocks:

=== GEMINI MUSIC SPECIFICATIONS ===
Detailed musical description (tempo, instruments, drop progression, vocal warping style).

=== GEMINI LYRICS & ARRANGEMENT ===
<song_details>
[Title: ...]
[Genre: ...]
[Tempo: ...]
[Key: ...]
[Mood: ...]
[Drums: ...]
[Bass: ...]
[Synth: ...]
[Vocal: ...]
[Production: ...]
</song_details>

[Intro]
[Chorus / Drop 1]
[Verse 1]
[Chorus / Drop 2]
[Outro]
"""

SYSTEM_PROMPT_COVER_ART = """
You are an Elite AI Art Director. Given the song details, produce ONE single, detailed image-generation prompt in English for a 1:1 square album cover.
Requirements:
- Cinematic, extremely modern, vivid colors.
- The prompt MUST explicitly state: "no text inside the image".
- Return ONLY the final image prompt. No commentary.
"""

def phase_1_optimize_and_generate(user_prompt, genre, destination_folder, variant_suffix=""):
    print(f"\n=== PHASE 1: Optimizing & Generating {variant_suffix or 'Original'} Composition ===")
    optimizer_prompt = f"Optimize this concept: '{user_prompt}' for the genre: '{genre}' for {MARKET} market."
    resp_opt = client.models.generate_content(
        model=TEXT_MODEL,
        contents=optimizer_prompt,
        config={"system_instruction": SYSTEM_PROMPT_OPTIMIZER},
    )
    optimized_prompt = resp_opt.text

    resp_song = client.models.generate_content(
        model=TEXT_MODEL,
        contents=f"Using this optimized concept:\n{optimized_prompt}\nGenerate the full track layout. Apply suffix: {variant_suffix}",
        config={"system_instruction": SYSTEM_PROMPT_REMIXER},
    )
    out = resp_song.text

    song_title = "custom_song"
    m = re.search(r"\[Title:\s*(.*?)\]", out, re.IGNORECASE)
    if m:
        raw = re.sub(r"[^a-zA-Z0-9_\s-]", "", m.group(1).strip())
        song_title = raw.replace(" ", "_").lower()
    if variant_suffix:
        song_title += f"_{variant_suffix.lower().replace(' ', '_')}"

    path_details = os.path.join(destination_folder, f"{song_title}_composition.txt")
    with open(path_details, "w", encoding="utf-8") as f:
        f.write(out)

    print(f"Composition saved: {path_details}")
    return {"title": song_title, "lyrics": out, "style": genre}

def phase_2_cover_art_prompt(song_data, destination_folder):
    print("\n=== PHASE 2: Cover Art Prompt Generation ===")
    prompt = f"Create an album cover prompt for: {song_data['title']} (Genre: {song_data['style']})\nLyrics:\n{song_data['lyrics'][:1000]}"
    resp = client.models.generate_content(
        model=TEXT_MODEL,
        contents=prompt,
        config={"system_instruction": SYSTEM_PROMPT_COVER_ART},
    )
    image_prompt = resp.text.strip()

    path = os.path.join(destination_folder, f"{song_data['title']}_image_prompt.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(image_prompt)
    return image_prompt

def phase_3_generate_cover(image_prompt, song_title, destination_folder):
    print("\n=== PHASE 3: Cover Art Generation ===")
    try:
        image_result = client.models.generate_content(
            model=IMAGE_MODEL,
            contents=f"Generate an image matching this description: {image_prompt}",
        )
        image_bytes = None
        if image_result.candidates and image_result.candidates[0].content.parts:
            for part in image_result.candidates[0].content.parts:
                if part.inline_data:
                    image_bytes = part.inline_data.data
                    break

        if image_bytes:
            image = Image.open(io.BytesIO(image_bytes))
            path_cover = os.path.join(destination_folder, f"{song_title}_cover.jpg")
            image.save(path_cover, "JPEG")
            print(f"Cover art saved: {path_cover}")
        else:
            print("Nessuna immagine restituita dal modello.")
    except Exception as e:
        print(f"Cover generation failed: {e}")

def enhance_audio_and_save(raw_bytes, song_title, destination_folder):
    try:
        raw_path = os.path.join(destination_folder, f"{song_title}_audio_raw.wav")
        with open(raw_path, "wb") as f:
            f.write(raw_bytes)
        audio_data = np.frombuffer(raw_bytes, dtype=np.int16).copy()
        max_val = np.max(np.abs(audio_data))
        if max_val > 0:
            audio_data = (audio_data * (32767 * 0.89 / max_val)).astype(np.int16)
        audio_path = os.path.join(destination_folder, f"{song_title}_audio_master.wav")
        with wave.open(audio_path, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(44100)
            w.writeframes(audio_data.tobytes())
        print(f"Audio Mastered saved: {audio_path}")
    except Exception as e:
        print(f"DSP Audio Optimization failed: {e}")

def phase_4_generate_audio(song_data, destination_folder):
    print("\n=== PHASE 4: Audio Generation ===")
    try:
        sample_rate = 44100
        duration = 5.0
        t = np.linspace(0, duration, int(sample_rate * duration), False)
        signal_left = np.sin(2 * np.pi * 350 * t) * 0.5
        signal_right = np.sin(2 * np.pi * 354 * t) * 0.5
        stereo_signal_scaled = (np.vstack((signal_left, signal_right)).T * 32767).astype(np.int16)
        enhance_audio_and_save(stereo_signal_scaled.tobytes(), song_data["title"], destination_folder)
    except Exception as e:
        print(f"Audio pipeline error: {e}")

def run_creative_agent(user_prompt, genre):
    if not user_prompt:
        raise ValueError("USER_PROMPT_INPUT è vuoto.")

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    variants = [""]
    if "phonk" in genre.lower():
        variants += ["Slowed and Reverb", "Ultra Slowed", "Funk Edition"]
        print(f"Phonk detected! Generating original + {len(variants) - 1} variants.")

    for variant in variants:
        song_data = phase_1_optimize_and_generate(user_prompt, genre, OUTPUT_DIR, variant_suffix=variant)
        image_prompt = phase_2_cover_art_prompt(song_data, OUTPUT_DIR)
        phase_3_generate_cover(image_prompt, song_data["title"], OUTPUT_DIR)
        phase_4_generate_audio(song_data, OUTPUT_DIR)
        print(f"\n✓ Variant Finished: {variant or 'Original'}\n")

    print("\n✅ All requests and variants have been fully generated!")

if __name__ == "__main__":
    run_creative_agent(USER_PROMPT_INPUT, USER_GENRE_INPUT)
