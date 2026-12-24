"""
Generatore 100% Python (0 token AI) di video Music Visualizer (16:9 YouTube + 9:16 TikTok/Shorts)
con testo in sovraimpressione sincronizzato dinamicamente all'andamento audio del brano
e generazione del file sottotitoli .srt.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

_SECTION_HDR_RE = re.compile(r"^\s*\[([^\]]+)\]\s*(.*)$")
_META_TAG_RE = re.compile(r"^\s*<\s*/?\s*song_details\s*>\s*$", re.IGNORECASE)
_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/system/fonts/Roboto-Bold.ttf",
)


def load_bold_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in _FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=max(12, int(size)))
            except OSError:
                continue
    return ImageFont.load_default()


def extract_accent_color(image_path: str | Path) -> tuple[int, int, int]:
    """Estrae un colore d'accento vivido dalla copertina per barre visualizer ed evidenziazione testi."""
    try:
        img = Image.open(image_path).convert("RGB").resize((64, 64), Image.Resampling.BILINEAR)
        arr = np.asarray(img, dtype=np.float32).reshape(-1, 3)
        max_c = arr.max(axis=1)
        min_c = arr.min(axis=1)
        sat = (max_c - min_c) / np.maximum(max_c, 1.0)
        bright = arr.mean(axis=1) / 255.0
        score = sat * 0.75 + bright * 0.25
        top_idx = np.argsort(score)[-24:]
        rgb = arr[top_idx].mean(axis=0)
        # Garantisce leggibilita' elevata su sfondo scuro
        boost = max(1.0, 200.0 / max(float(rgb.max()), 1.0))
        r = int(min(255, max(90, rgb[0] * boost)))
        g = int(min(255, max(90, rgb[1] * boost)))
        b = int(min(255, max(90, rgb[2] * boost)))
        return (r, g, b)
    except Exception:
        return (255, 210, 64)


def parse_lyrics_lines(lyrics_text: str) -> list[dict[str, Any]]:
    """Estrae righe cantabili dal testo strutturato ignorando metadati e tag tecnici."""
    lines_out: list[dict[str, Any]] = []
    current_section = "Verse"
    in_meta = False

    for raw in str(lyrics_text or "").splitlines():
        s = raw.strip()
        if not s:
            continue
        if _META_TAG_RE.match(s):
            in_meta = not s.lower().startswith("</")
            continue
        if in_meta or s.startswith("==="):
            continue

        m = _SECTION_HDR_RE.match(s)
        if m:
            hdr = m.group(1).strip()
            rest = m.group(2).strip().strip('"').strip("'")
            if ":" in hdr and any(
                hdr.lower().startswith(k)
                for k in (
                    "title:",
                    "genre:",
                    "tempo:",
                    "key:",
                    "mood:",
                    "drums:",
                    "bass:",
                    "synth:",
                    "vocal:",
                    "production:",
                    "duration:",
                    "time signature:",
                    "concept:",
                )
            ):
                continue
            current_section = hdr.split(":", 1)[0].strip() or "Verse"
            if rest and len(rest) >= 2:
                lines_out.append({"section": current_section, "text": rest})
            continue

        cleaned = s.strip('"').strip("'").strip()
        if cleaned.startswith("(") and cleaned.endswith(")") and len(cleaned) < 28:
            continue
        if len(cleaned) >= 2:
            lines_out.append({"section": current_section, "text": cleaned})

    return lines_out


def analyze_audio_features(
    samples: np.ndarray,
    sr: int,
    *,
    fps: int = 24,
    num_bars: int = 28,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Calcola da array PCM mono/stereo:
      - bass_env: energia bassi 30-160 Hz (zoom + vibrazione cover)
      - bars_env: 28 bande FFT 50-8000 Hz (barre music visualizer)
      - vocal_env: energia banda vocale 300-3400 Hz (allineamento ritmico del testo)
    """
    arr = np.asarray(samples, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr.mean(axis=1)
    if arr.size == 0:
        return (
            np.zeros(1, dtype=np.float32),
            np.zeros((1, num_bars), dtype=np.float32),
            np.zeros(1, dtype=np.float32),
        )

    duration = max(0.1, float(arr.shape[0]) / float(sr))
    n_frames = max(1, int(np.ceil(duration * fps)))
    win_size = 1024
    hop = max(1, int(sr / fps))

    bass_env = np.zeros(n_frames, dtype=np.float32)
    vocal_env = np.zeros(n_frames, dtype=np.float32)
    bars_env = np.zeros((n_frames, num_bars), dtype=np.float32)

    freqs = np.fft.rfftfreq(win_size, d=1.0 / sr)
    bass_mask = (freqs >= 30.0) & (freqs <= 160.0)
    vocal_mask = (freqs >= 300.0) & (freqs <= 3400.0)
    bar_edges = np.geomspace(50.0, 8000.0, num_bars + 1)
    window = np.hanning(win_size).astype(np.float32)

    for i in range(n_frames):
        start = i * hop
        chunk = arr[start : start + win_size]
        if chunk.shape[0] < win_size:
            chunk = np.pad(chunk, (0, win_size - chunk.shape[0]))
        spec = np.abs(np.fft.rfft(chunk * window))
        if np.any(bass_mask):
            bass_env[i] = float(np.mean(spec[bass_mask]))
        if np.any(vocal_mask):
            vocal_env[i] = float(np.mean(spec[vocal_mask]))
        for b in range(num_bars):
            m = (freqs >= bar_edges[b]) & (freqs < bar_edges[b + 1])
            if np.any(m):
                bars_env[i, b] = float(np.mean(spec[m]))

    for env in (bass_env, vocal_env):
        p98 = float(np.percentile(env, 98)) or 1.0
        np.clip(env / p98, 0.0, 1.0, out=env)
    bars_p98 = float(np.percentile(bars_env, 98)) or 1.0
    np.clip(bars_env / bars_p98, 0.0, 1.0, out=bars_env)

    for i in range(1, n_frames):
        bass_env[i] = 0.65 * bass_env[i] + 0.35 * bass_env[i - 1]
        vocal_env[i] = 0.55 * vocal_env[i] + 0.45 * vocal_env[i - 1]
        bars_env[i] = 0.60 * bars_env[i] + 0.40 * bars_env[i - 1]

    return bass_env, bars_env, vocal_env


def _count_syllable_weight(text: str) -> float:
    words = re.findall(r"[A-Za-zÀ-ÿ0-9']+", str(text or ""))
    vowels = re.findall(r"[aeiouàèéìòóù]+", str(text or "").lower())
    return max(2.0, float(len(vowels)) * 0.8 + float(len(words)) * 0.45)


def align_lyrics_to_audio(
    lyrics_lines: list[dict[str, Any]],
    duration: float,
    vocal_env: np.ndarray | None = None,
    *,
    fps: int = 24,
) -> list[dict[str, Any]]:
    """
    Sincronizza le righe del testo lungo l'andamento della canzone usando l'inviluppo
    di energia vocale (300-3400 Hz) + peso sillabico:
      - salta automaticamente l'intro silenzioso/strumentale
      - accelera/rallenta in base ai picchi di energia vocale
      - mantiene ogni riga leggibile senza sovrapposizioni
    """
    if not lyrics_lines or duration <= 0.2:
        return []

    start_sec = min(2.0, duration * 0.05)
    end_sec = max(start_sec + 0.5, duration - min(2.0, duration * 0.04))

    if vocal_env is not None and len(vocal_env) >= max(4, fps):
        active_idx = np.where(vocal_env >= 0.16)[0]
        if active_idx.size > 0:
            detected_start = float(active_idx[0]) / float(fps)
            detected_end = float(active_idx[-1]) / float(fps)
            if detected_end - detected_start >= max(2.0, duration * 0.25):
                start_sec = min(detected_start, duration * 0.25)
                end_sec = min(duration - 0.15, max(detected_end + 0.4, start_sec + 1.0))

        # Funzione cumulativa di energia vocale per mappare i pesi sillabici sui segmenti cantati
        i0 = max(0, min(len(vocal_env) - 1, int(start_sec * fps)))
        i1 = max(i0 + 1, min(len(vocal_env), int(end_sec * fps)))
        seg_energy = np.maximum(vocal_env[i0:i1], 0.12)
        cum = np.cumsum(seg_energy, dtype=np.float64)
        total_e = float(cum[-1]) if cum.size > 0 else 1.0
        cum_norm = cum / max(total_e, 1e-6)
    else:
        i0 = 0
        cum_norm = None

    weights = [_count_syllable_weight(item.get("text", "")) for item in lyrics_lines]
    # Leggera pausa extra al cambio di sezione (es. Verse -> Chorus)
    for idx in range(1, len(lyrics_lines)):
        if lyrics_lines[idx].get("section") != lyrics_lines[idx - 1].get("section"):
            weights[idx] += 1.2

    tot_w = sum(weights) or 1.0
    fracs = [0.0]
    acc = 0.0
    for w in weights:
        acc += w / tot_w
        fracs.append(min(1.0, acc))

    def _frac_to_time(frac: float) -> float:
        if cum_norm is None or cum_norm.size == 0:
            return start_sec + frac * (end_sec - start_sec)
        pos = int(np.searchsorted(cum_norm, frac, side="left"))
        pos = min(max(pos, 0), cum_norm.size - 1)
        return float(i0 + pos) / float(fps)

    cues: list[dict[str, Any]] = []
    for idx, item in enumerate(lyrics_lines):
        t_start = _frac_to_time(fracs[idx])
        t_end = _frac_to_time(fracs[idx + 1])
        if cues and t_start < cues[-1]["end"]:
            t_start = cues[-1]["end"]
        if t_end <= t_start + 0.35:
            t_end = min(duration, t_start + 0.8)
        cues.append(
            {
                "index": idx,
                "section": str(item.get("section") or "Verse"),
                "text": str(item.get("text") or "").strip(),
                "start": round(t_start, 3),
                "end": round(t_end, 3),
            }
        )
    return cues


def _fmt_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000.0)))
    h = ms_total // 3_600_000
    m = (ms_total % 3_600_000) // 60_000
    s = (ms_total % 60_000) // 1000
    ms = ms_total % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt_file(cues: list[dict[str, Any]], srt_path: str | Path) -> Path:
    out_p = Path(srt_path)
    blocks: list[str] = []
    for idx, cue in enumerate(cues, start=1):
        blocks.append(
            f"{idx}\n"
            f"{_fmt_srt_time(float(cue['start']))} --> {_fmt_srt_time(float(cue['end']))}\n"
            f"{cue['text']}\n"
        )
    out_p.write_text("\n".join(blocks), encoding="utf-8")
    return out_p


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> list[str]:
    words = str(text or "").split()
    if not words:
        return []
    lines: list[str] = []
    cur: list[str] = []
    for w in words:
        cand = " ".join(cur + [w])
        bbox = draw.textbbox((0, 0), cand, font=font)
        if bbox[2] - bbox[0] <= max_width or not cur:
            cur.append(w)
        else:
            lines.append(" ".join(cur))
            cur = [w]
    if cur:
        lines.append(" ".join(cur))
    return lines[:2]


def _draw_karaoke_overlay(
    frame: Image.Image,
    cues: list[dict[str, Any]],
    t: float,
    *,
    width: int,
    height: int,
    accent: tuple[int, int, int],
    song_title: str,
    font_title: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    font_active: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    font_neighbor: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    lyric_box_y: int,
) -> None:
    is_vertical = height > width
    max_text_w = int(width * (0.86 if is_vertical else 0.78))

    # Fascia scura semi-trasparente per leggibilita' del testo
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)

    box_h = 310 if is_vertical else 210
    box_top = max(0, min(height - box_h - 24, lyric_box_y))
    pad_x = int(width * 0.05)
    odraw.rounded_rectangle(
        [pad_x, box_top, width - pad_x, box_top + box_h],
        radius=26,
        fill=(10, 12, 18, 178),
        outline=(*accent, 145),
        width=2,
    )

    # Titolo discreto in alto
    if song_title:
        tb = odraw.textbbox((0, 0), song_title, font=font_title)
        tw = tb[2] - tb[0]
        odraw.text(
            ((width - tw) // 2, 46 if is_vertical else 28),
            song_title,
            font=font_title,
            fill=(245, 245, 250, 220),
            stroke_width=2,
            stroke_fill=(0, 0, 0, 220),
        )

    active_idx = -1
    for i, c in enumerate(cues):
        if float(c["start"]) <= t <= float(c["end"]):
            active_idx = i
            break
        if float(c["start"]) > t:
            active_idx = max(0, i - 1) if i > 0 else 0
            break
    if active_idx == -1 and cues:
        active_idx = len(cues) - 1

    if active_idx >= 0 and cues:
        cur = cues[active_idx]
        prev_txt = cues[active_idx - 1]["text"] if active_idx > 0 else ""
        next_txt = cues[active_idx + 1]["text"] if active_idx + 1 < len(cues) else ""

        c_start = float(cur["start"])
        c_end = max(c_start + 0.1, float(cur["end"]))
        progress = float(np.clip((t - c_start) / (c_end - c_start), 0.0, 1.0))

        # Riga precedente (attenuata)
        if prev_txt:
            prev_wrapped = _wrap_text(odraw, prev_txt, font_neighbor, max_text_w)[0]
            pb = odraw.textbbox((0, 0), prev_wrapped, font=font_neighbor)
            pw = pb[2] - pb[0]
            odraw.text(
                ((width - pw) // 2, box_top + (24 if is_vertical else 18)),
                prev_wrapped,
                font=font_neighbor,
                fill=(185, 190, 205, 155),
            )

        # Riga attiva con effetto karaoke parola-per-parola
        active_lines = _wrap_text(odraw, cur["text"], font_active, max_text_w)
        total_words = max(1, sum(len(ln.split()) for ln in active_lines))
        lit_words = max(1, int(np.ceil(progress * total_words)))
        word_cursor = 0
        line_h = 56 if is_vertical else 44
        base_y = box_top + (92 if is_vertical else 62)

        for li, line_str in enumerate(active_lines):
            words = line_str.split()
            lb = odraw.textbbox((0, 0), line_str, font=font_active)
            lw = lb[2] - lb[0]
            x_cur = (width - lw) // 2
            y_cur = base_y + li * line_h
            for w in words:
                w_disp = w + " "
                wb = odraw.textbbox((0, 0), w_disp, font=font_active)
                ww = wb[2] - wb[0]
                is_lit = word_cursor < lit_words
                fill_col = (*accent, 255) if is_lit else (255, 255, 255, 235)
                odraw.text(
                    (x_cur, y_cur),
                    w,
                    font=font_active,
                    fill=fill_col,
                    stroke_width=3,
                    stroke_fill=(0, 0, 0, 240),
                )
                x_cur += ww
                word_cursor += 1

        # Barra di avanzamento della frase attiva
        bar_w = int((width - 2 * pad_x) * 0.72)
        bar_x0 = (width - bar_w) // 2
        bar_y = box_top + box_h - (66 if is_vertical else 52)
        odraw.rounded_rectangle([bar_x0, bar_y, bar_x0 + bar_w, bar_y + 6], radius=3, fill=(255, 255, 255, 55))
        fill_w = max(6, int(bar_w * progress))
        odraw.rounded_rectangle([bar_x0, bar_y, bar_x0 + fill_w, bar_y + 6], radius=3, fill=(*accent, 240))

        # Riga successiva (anteprima)
        if next_txt:
            next_wrapped = _wrap_text(odraw, next_txt, font_neighbor, max_text_w)[0]
            nb = odraw.textbbox((0, 0), next_wrapped, font=font_neighbor)
            nw = nb[2] - nb[0]
            odraw.text(
                ((width - nw) // 2, box_top + box_h - (46 if is_vertical else 36)),
                next_wrapped,
                font=font_neighbor,
                fill=(210, 215, 230, 175),
            )

    frame.alpha_composite(overlay)


def build_visualizer_frame_renderer(
    *,
    image_path: str | Path,
    bass_env: np.ndarray,
    bars_env: np.ndarray,
    cues: list[dict[str, Any]],
    size: tuple[int, int],
    fps: int = 24,
    song_title: str = "",
):
    """Restituisce la funzione `make_frame(t) -> np.ndarray RGB` per rendering video o test."""
    width, height = size
    is_vertical = height > width
    accent = extract_accent_color(image_path)

    orig = Image.open(image_path).convert("RGB")
    bg_scale = max(width / orig.width, height / orig.height)
    bg_w, bg_h = int(orig.width * bg_scale), int(orig.height * bg_scale)
    bg = orig.resize((bg_w, bg_h), Image.Resampling.LANCZOS)
    left = (bg_w - width) // 2
    top = (bg_h - height) // 2
    bg = bg.crop((left, top, left + width, top + height))
    bg = bg.filter(ImageFilter.GaussianBlur(radius=30))
    bg = ImageEnhance.Brightness(bg).enhance(0.35).convert("RGBA")

    base_cover = int(width * 0.62) if is_vertical else int(height * 0.44)
    cover_base = orig.resize((base_cover, base_cover), Image.Resampling.LANCZOS).convert("RGBA")

    cover_cx = width // 2
    cover_cy = int(height * 0.34) if is_vertical else int(height * 0.35)

    num_bars = bars_env.shape[1]
    vis_w = int(width * 0.78) if is_vertical else int(width * 0.56)
    vis_x0 = (width - vis_w) // 2
    vis_base_y = cover_cy + (base_cover // 2) + (155 if is_vertical else 115)
    max_bar_h = 135 if is_vertical else 92
    bar_slot = vis_w / max(1, num_bars)
    bar_w = max(4, int(bar_slot * 0.62))

    lyric_box_y = vis_base_y + (34 if is_vertical else 24)

    font_title = load_bold_font(34 if is_vertical else 30)
    font_active = load_bold_font(44 if is_vertical else 36)
    font_neighbor = load_bold_font(28 if is_vertical else 24)
    n_frames = len(bass_env)

    def make_frame(t: float) -> np.ndarray:
        idx = min(max(0, int(t * fps)), n_frames - 1)
        bass = float(bass_env[idx])
        bars = bars_env[idx]

        frame = bg.copy()

        # 1) Copertina centrale con zoom + vibrazione sui bassi
        scale = 1.0 + 0.075 * bass
        cur_sz = int(base_cover * scale)
        cov = cover_base.resize((cur_sz, cur_sz), Image.Resampling.BILINEAR)
        shake = 9.0 * max(0.0, bass - 0.35)
        dx = int(np.sin(idx * 2.3) * shake)
        dy = int(np.cos(idx * 3.1) * shake)
        px = cover_cx - (cur_sz // 2) + dx
        py = cover_cy - (cur_sz // 2) + dy
        frame.paste(cov, (px, py), cov)

        # 2) Barre audio visualizer reattive con colore d'accento estratto dalla cover
        draw = ImageDraw.Draw(frame)
        for b in range(num_bars):
            bh = max(6, int(float(bars[b]) * max_bar_h))
            x0 = int(vis_x0 + b * bar_slot)
            x1 = x0 + bar_w
            y0 = vis_base_y - bh
            y1 = vis_base_y
            col = (*accent, 235) if (b % 2 == 0) else (255, 255, 255, 225)
            draw.rounded_rectangle([x0, y0, x1, y1], radius=bar_w // 2, fill=col)

        # 3) Testo sincronizzato in sovraimpressione stile karaoke
        _draw_karaoke_overlay(
            frame,
            cues,
            t,
            width=width,
            height=height,
            accent=accent,
            song_title=song_title,
            font_title=font_title,
            font_active=font_active,
            font_neighbor=font_neighbor,
            lyric_box_y=lyric_box_y,
        )
        return np.asarray(frame.convert("RGB"), dtype=np.uint8)

    return make_frame


def create_promo_lyric_videos(
    *,
    image_path: str | Path,
    audio_path: str | Path,
    lyrics_text: str,
    song_slug: str,
    display_title: str,
    destination_folder: str | Path,
    fps: int = 24,
) -> dict[str, Any]:
    """
    Genera:
      - {song_slug}_lyrics.srt
      - {song_slug}_tiktok_9x16.mp4 (1080x1920 music visualizer + synced lyrics)
      - {song_slug}_youtube_16x9.mp4 (1920x1080 music visualizer + synced lyrics)
    """
    from moviepy import AudioFileClip, VideoClip

    dest = Path(destination_folder)
    dest.mkdir(parents=True, exist_ok=True)
    audio_clip = AudioFileClip(str(audio_path))
    try:
        sr = 22050
        samples = audio_clip.to_soundarray(fps=sr)
        bass_env, bars_env, vocal_env = analyze_audio_features(samples, sr, fps=fps)
        parsed_lines = parse_lyrics_lines(lyrics_text)
        cues = align_lyrics_to_audio(
            parsed_lines, float(audio_clip.duration), vocal_env, fps=fps
        )

        srt_path = write_srt_file(cues, dest / f"{song_slug}_lyrics.srt")
        created_videos: list[str] = []

        for label, size in (("tiktok_9x16", (1080, 1920)), ("youtube_16x9", (1920, 1080))):
            out_mp4 = dest / f"{song_slug}_{label}.mp4"
            make_frame = build_visualizer_frame_renderer(
                image_path=image_path,
                bass_env=bass_env,
                bars_env=bars_env,
                cues=cues,
                size=size,
                fps=fps,
                song_title=display_title[:52],
            )
            clip = VideoClip(make_frame, duration=audio_clip.duration)
            clip = clip.with_audio(audio_clip) if hasattr(clip, "with_audio") else clip.set_audio(audio_clip)
            try:
                clip.write_videofile(
                    str(out_mp4),
                    fps=fps,
                    codec="libx264",
                    audio_codec="aac",
                    audio_bitrate="320k",
                    preset="medium",
                    ffmpeg_params=["-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
                    temp_audiofile=str(dest / f"temp-audio-{label}.m4a"),
                    remove_temp=True,
                )
                created_videos.append(str(out_mp4))
            finally:
                clip.close()

        coverage = 0.0
        if cues and audio_clip.duration > 0:
            coverage = min(1.0, (cues[-1]["end"] - cues[0]["start"]) / float(audio_clip.duration))
        return {
            "videos": created_videos,
            "srt_path": str(srt_path),
            "cues_count": len(cues),
            "duration_s": round(float(audio_clip.duration), 2),
            "lyric_coverage": round(coverage, 3),
        }
    finally:
        audio_clip.close()
