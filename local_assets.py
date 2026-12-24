"""Import di asset già pronti: master audio, copertina 3000x3000 e metadati locali.

Serve a `main.py --audio/--cover`: con un WAV/MP3 esportato da un altro strumento
(es. Suno o Udio) la pipeline non usa Lyria e non richiede chiavi AI.
"""
from __future__ import annotations

import json
import os
import re
import subprocess

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont, ImageOps

MASTER_LUFS = -12.0
MASTER_TRUE_PEAK = -1.0
MASTER_LRA = 11.0
COVER_SIZE = 3000
AUDIO_EXTENSIONS = (".wav", ".mp3")
COVER_EXTENSIONS = (".png", ".jpg", ".jpeg")
# Pillow resta <12 per il vincolo di moviepy 2.2.1: limitiamo formati e pixel
# accettati prima di decodificare immagini non fidate.
MAX_IMAGE_PIXELS = 40_000_000
ALLOWED_IMAGE_FORMATS = ("JPEG", "PNG", "WEBP")
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

_FFMPEG_TIMEOUT = 900


def check_input(path: str, extensions: tuple[str, ...], label: str) -> str:
    if not path or not os.path.isfile(path):
        raise ValueError(f"{label}: file non trovato: {path!r}")
    if not path.lower().endswith(extensions):
        raise ValueError(f"{label}: formato non supportato (ammessi: {', '.join(extensions)}).")
    return path


def open_untrusted_image(source) -> Image.Image:
    """Apre un'immagine controllando formato e dimensioni prima della decodifica."""
    image = Image.open(source)
    if image.format not in ALLOWED_IMAGE_FORMATS:
        raise ValueError(f"Formato immagine non ammesso: {image.format}")
    if image.width * image.height > MAX_IMAGE_PIXELS:
        raise ValueError("Immagine troppo grande.")
    return image


def _ffmpeg(args: list[str]) -> str:
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", *args]
    proc = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=_FFMPEG_TIMEOUT)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg fallito: {proc.stderr.strip()[-600:]}")
    return proc.stderr


def master_to_wav(source: str, destination: str) -> str:
    """Loudnorm in due passate a -12 LUFS, WAV PCM 24 bit 44,1 kHz stereo."""
    target = f"loudnorm=I={MASTER_LUFS}:TP={MASTER_TRUE_PEAK}:LRA={MASTER_LRA}"
    report = _ffmpeg(["-i", source, "-vn", "-af", f"{target}:print_format=json", "-f", "null", "-"])
    audio_filter = target
    match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", report)
    if match:
        data = json.loads(match.group(0))
        keys = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
        if all(str(data.get(k, "")).lstrip("-").replace(".", "", 1).isdigit() for k in keys):
            audio_filter = (
                f"{target}:measured_I={data['input_i']}:measured_TP={data['input_tp']}"
                f":measured_LRA={data['input_lra']}:measured_thresh={data['input_thresh']}"
                f":offset={data['target_offset']}:linear=true"
            )
    _ffmpeg(["-i", source, "-vn", "-af", audio_filter, "-ar", "44100", "-ac", "2", "-c:a", "pcm_s24le", destination])
    return destination


def prepare_cover(source: str, destination: str) -> str:
    """Ritaglio centrale quadrato e ridimensionamento a 3000x3000 JPEG."""
    with open_untrusted_image(source) as image:
        square = ImageOps.fit(image.convert("RGB"), (COVER_SIZE, COVER_SIZE), Image.Resampling.LANCZOS)
    square.save(destination, "JPEG", quality=95)
    return destination


def placeholder_cover(title: str, destination: str) -> str:
    """Copertina locale (gradiente + titolo) quando non c'è né --cover né una chiave AI."""
    seed = sum(map(ord, title))
    top = (40 + seed % 120, 20 + seed % 60, 90 + seed % 140)
    gradient = Image.linear_gradient("L").resize((COVER_SIZE, COVER_SIZE))
    image = Image.composite(Image.new("RGB", gradient.size, (8, 8, 16)), Image.new("RGB", gradient.size, top), gradient)
    draw = ImageDraw.Draw(image)
    size = 280
    while True:
        font = ImageFont.load_default(size=size)
        if size <= 60 or draw.textlength(title, font=font) <= COVER_SIZE - 300:
            break
        size -= 20
    draw.text((COVER_SIZE / 2, COVER_SIZE / 2), title, font=font, fill=(255, 255, 255), anchor="mm")
    image.save(destination, "JPEG", quality=95)
    return destination


def title_from_path(path: str) -> str:
    stem = os.path.splitext(os.path.basename(path))[0]
    return re.sub(r"[_\-]+", " ", stem).strip().title() or "Untitled"


def slugify(title: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9\s_-]", "", title).strip()
    return re.sub(r"\s+", "_", cleaned).lower() or "track"


def local_song_data(title: str, genre: str, artist: str) -> dict:
    """Metadati minimi per video e bozza YouTube, senza chiamate AI."""
    tag = re.sub(r"[^a-zA-Z0-9]", "", genre) or "music"
    return {
        "slug": slugify(title),
        "display_title": title,
        "style": genre,
        "bpm": 0,
        "lyrics": "",
        "youtube_title": f"{title} - {artist}",
        "youtube_titles": [f"{title} - {artist}"],
        "youtube_description": f"{title} by {artist}. #{tag}",
        "hashtags": [tag, "NewMusic"],
        "thumbnail_hook": title.upper(),
        "hook_variants": [],
        "cover_art_prompt": "",
    }
