import io
import os
import re
from PIL import Image
from google import genai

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
# WORKFLOW AGENT ORCHESTRATOR
# ============================================================
def run_creative_agent(theme, genre):
    if not theme:
        raise ValueError("USER_PROMPT_INPUT è vuoto.")

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    song_data = phase_1_generate_song(theme, genre, OUTPUT_DIR)
    image_prompt = phase_2_cover_art_prompt(song_data, OUTPUT_DIR)
    phase_3_generate_cover(image_prompt, song_data["title"], OUTPUT_DIR)

    print("\n✨ [COMPLETATO] Testi, specifiche musicali e copertina 3000x3000 salvati in output/!")


if __name__ == "__main__":
    run_creative_agent(USER_PROMPT_INPUT, USER_GENRE_INPUT)
