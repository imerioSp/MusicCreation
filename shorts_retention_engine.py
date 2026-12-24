"""Ottimizzazione degli Shorts per la retention."""

import math
import os
import re
from dataclasses import dataclass
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ENABLE_SHORTS_RETENTION_FX = (
    os.environ.get("ENABLE_SHORTS_RETENTION_FX", "1").strip().lower() not in ("0", "false", "no", "off")
)

_STAGE_CUE_RE = re.compile(r"\([^()]*\)")
_SECTION_LINE_RE = re.compile(r"^\s*\[[^\]]{1,60}\]\s*$")
_SONG_DETAILS_RE = re.compile(r"<song_details>.*?</song_details>", re.IGNORECASE | re.DOTALL)
_SRT_TIME_RE = re.compile(
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})"
)


def _run_ffmpeg(cmd: list[str], label: str = "ffmpeg") -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        err_tail = (proc.stderr or proc.stdout or "").strip()[-450:]
        raise RuntimeError(f"{label} fallito (rc={proc.returncode}): {err_tail}")


def extract_bpm(song_data: dict | None, default_bpm: float = 130.0) -> float:
    """Estrae il BPM da song_data (campi diretti o testo composizione), clampato in [70, 200]."""
    if isinstance(song_data, dict):
        for key in ("bpm", "tempo"):
            val = song_data.get(key)
            if isinstance(val, (int, float)) and 60 <= float(val) <= 220:
                return round(float(val), 1)
            if isinstance(val, str):
                m = re.search(r"(\d{2,3}(?:\.\d+)?)", val)
                if m:
                    num = float(m.group(1))
                    if 60 <= num <= 220:
                        return round(num, 1)

        blob = "\n".join(
            str(song_data.get(k) or "")
            for k in ("lyrics", "music_specs", "style", "youtube_description")
        )
        m_bpm = re.search(r"(?:tempo\s*[:=]\s*|\[tempo:\s*)?(\d{2,3}(?:\.\d+)?)\s*bpm\b", blob, re.IGNORECASE)
        if m_bpm:
            num = float(m_bpm.group(1))
            if 60 <= num <= 220:
                return round(num, 1)

    return max(70.0, min(200.0, float(default_bpm)))


def _split_into_punchy_chunks(line: str, max_words: int = 4, max_chars: int = 28) -> list[str]:
    """Spezza una riga lunga in blocchi brevi (2-4 parole) leggibili istantaneamente su mobile."""
    words = line.split()
    if not words:
        return []
    if len(words) <= max_words and len(line) <= max_chars:
        return [line]

    chunks: list[str] = []
    cur: list[str] = []
    for w in words:
        cand = " ".join(cur + [w])
        if cur and (len(cur) >= max_words or len(cand) > max_chars):
            chunks.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        chunks.append(" ".join(cur))

    # Evita una parola orfana solitaria in coda se puo essere unita al chunk precedente
    if len(chunks) >= 2 and len(chunks[-1].split()) == 1 and len(chunks[-2]) + len(chunks[-1]) + 1 <= max_chars + 6:
        chunks[-2] = f"{chunks[-2]} {chunks[-1]}"
        chunks.pop()
    return chunks


def extract_clean_lyric_lines(song_data: dict | None) -> list[str]:
    """Estrae solo i versi cantati puliti (niente specifiche musicali, tag [Chorus] o note di regia)."""
    if not isinstance(song_data, dict):
        return []
    raw = str(song_data.get("lyrics") or "")
    if not raw.strip():
        return []

    marker = "=== GEMINI LYRICS & ARRANGEMENT ==="
    if marker in raw:
        raw = raw.split(marker, 1)[1]
    raw = _SONG_DETAILS_RE.sub("", raw)

    chunks: list[str] = []
    for raw_line in raw.splitlines():
        s = raw_line.strip()
        if not s or s.startswith("===") or _SECTION_LINE_RE.match(s):
            continue
        if re.match(r"^\[[A-Za-z0-9 _-]+:[^\]]*\]$", s):
            continue
        # Rimuove eventuali prefissi [Verse 1] in linea e note tra parentesi
        s = re.sub(r"^\s*\[[^\]]{1,40}\]\s*", "", s)
        s = _STAGE_CUE_RE.sub("", s)
        s = s.strip(' "\'“”‘’•-*')
        s = re.sub(r"\s+", " ", s).strip()
        if len(re.findall(r"[A-Za-z0-9À-ÿ]", s)) < 2:
            continue
        chunks.extend(_split_into_punchy_chunks(s))
    return chunks


def _srt_ts_to_sec(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600.0 + int(m) * 60.0 + int(s) + (int(ms) / 1000.0)


def parse_srt_file(srt_path: str) -> list[dict]:
    """Legge un file .srt esistente in una lista di cue [{'start': float, 'end': float, 'text': str}]."""
    if not srt_path or not os.path.exists(srt_path):
        return []
    try:
        raw = Path(srt_path).read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return []

    blocks = re.split(r"\r?\n\s*\r?\n", raw.strip())
    cues: list[dict] = []
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        ts_idx = next((i for i, ln in enumerate(lines) if _SRT_TIME_RE.search(ln)), None)
        if ts_idx is None or ts_idx + 1 >= len(lines):
            continue
        m = _SRT_TIME_RE.search(lines[ts_idx])
        if not m:
            continue
        start_s = _srt_ts_to_sec(*m.groups()[:4])
        end_s = _srt_ts_to_sec(*m.groups()[4:])
        text = " ".join(lines[ts_idx + 1 :])
        text = re.sub(r"<[^>]+>", "", text)
        text = _STAGE_CUE_RE.sub("", text).strip()
        if end_s > start_s and text:
            cues.append({"start": round(start_s, 3), "end": round(end_s, 3), "text": text})
    return cues


def _sec_to_srt_ts(sec: float) -> str:
    ms_total = max(0, int(round(float(sec) * 1000.0)))
    hrs, rem = divmod(ms_total, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def write_estimated_srt(timeline: list[dict], srt_out_path: str) -> str:
    """Salva una timeline di lyrics in formato SubRip (.srt) pulito."""
    if not timeline:
        return ""
    blocks = []
    for idx, cue in enumerate(timeline, start=1):
        blocks.append(
            f"{idx}\n{_sec_to_srt_ts(cue['start'])} --> {_sec_to_srt_ts(cue['end'])}\n{cue['text']}"
        )
    Path(srt_out_path).write_text("\n\n".join(blocks) + "\n", encoding="utf-8")
    return srt_out_path


def build_lyric_timeline(
    song_data: dict | None,
    total_duration_sec: float,
    srt_path: str | None = None,
) -> list[dict]:
    """Costruisce la timeline temporizzata dei lyrics (da .srt reale se disponibile, altrimenti pesata sui versi)."""
    if srt_path and os.path.exists(srt_path):
        parsed = parse_srt_file(srt_path)
        if parsed:
            return parsed

    chunks = extract_clean_lyric_lines(song_data)
    dur = float(total_duration_sec or 0.0)
    if not chunks or dur <= 4.0:
        return []

    intro_pad = min(4.0, dur * 0.06)
    outro_pad = min(4.0, dur * 0.06)
    usable = max(3.0, dur - intro_pad - outro_pad)

    weights = [max(4.0, float(len(c)) + 2.0) for c in chunks]
    tot_w = sum(weights)
    t_cur = intro_pad
    timeline: list[dict] = []

    for text, w in zip(chunks, weights):
        seg = usable * (w / tot_w)
        seg = max(0.85, seg)
        t_end = min(dur - 0.15, t_cur + seg)
        if t_end <= t_cur + 0.25:
            break
        timeline.append({"start": round(t_cur, 3), "end": round(t_end, 3), "text": text})
        t_cur = t_end
        if t_cur >= dur - 0.2:
            break
    return timeline


def snap_loop_window_to_beat(
    bass_env,
    raw_start_sec: float,
    bpm: float,
    fps: int = 60,
    min_dur: float = 15.0,
    max_dur: float = 20.0,
    target_dur: float = 18.0,
) -> tuple[float, float, int]:
    """Aggancia start_sec al downbeat piu netto (+/-0.6s) e la durata a un multiplo esatto di battute."""
    arr = np.asarray(bass_env, dtype=np.float64) if bass_env is not None else np.array([], dtype=np.float64)
    n = len(arr)
    eff_fps = max(1, int(fps))
    total_dur = (n / float(eff_fps)) if n > 0 else float(target_dur)
    eff_bpm = max(70.0, min(200.0, float(bpm or 130.0)))

    # 1) Snap dell'inizio sul picco d'attacco dei bassi entro +/-0.60s
    snapped_start = max(0.0, float(raw_start_sec or 0.0))
    if n >= eff_fps * 2:
        center_idx = int(round(snapped_start * eff_fps))
        rad = int(round(0.60 * eff_fps))
        lo = max(1, center_idx - rad)
        hi = min(n - 1, center_idx + rad)
        if hi > lo:
            onset = np.maximum(0.0, np.diff(arr, prepend=arr[0]))
            seg_onset = onset[lo : hi + 1]
            seg_energy = arr[lo : hi + 1]
            o_norm = seg_onset / (float(np.max(seg_onset)) + 1e-9)
            e_norm = seg_energy / (float(np.max(seg_energy)) + 1e-9)
            score = (0.65 * o_norm) + (0.35 * e_norm)
            best_rel = int(np.argmax(score))
            snapped_start = round((lo + best_rel) / float(eff_fps), 3)

    # 2) Durata agganciata a multipli esatti di battuta (4 beat) dentro [min_dur, max_dur]
    beat_sec = 60.0 / eff_bpm
    bar_sec = 4.0 * beat_sec
    avail = max(1.0, total_dur - snapped_start)

    candidates: list[tuple[float, float, int]] = []
    max_bars = max(1, int(math.floor(min(max_dur, avail) / bar_sec)))
    for bars in range(1, max_bars + 1):
        d = bars * bar_sec
        if min_dur <= d <= min(max_dur, avail):
            candidates.append((abs(d - target_dur), d, bars))

    if candidates:
        candidates.sort(key=lambda x: x[0])
        _, loop_dur, n_bars = candidates[0]
        return round(snapped_start, 3), round(loop_dur, 3), n_bars

    # Fallback: allinea a multipli di mezza battuta (2 beat) se le battute intere non rientrano
    half_bar = 2.0 * beat_sec
    best_hb = max(1, int(round(min(target_dur, avail) / half_bar)))
    loop_dur = min(avail, best_hb * half_bar)
    if loop_dur > max_dur:
        loop_dur = max(1.0, math.floor(max_dur / half_bar) * half_bar)
    return round(snapped_start, 3), round(loop_dur, 3), max(1, int(round(loop_dur / bar_sec)))


def slice_lyrics_for_clip(
    timeline: list[dict],
    start_sec: float,
    duration_sec: float,
    max_cues: int = 12,
) -> list[dict]:
    """Estrae e riposiziona a t=0 i cue di testo che cadono dentro la clip 9:16."""
    end_sec = start_sec + duration_sec
    sliced: list[dict] = []
    for cue in timeline or []:
        c_start = float(cue.get("start", 0.0))
        c_end = float(cue.get("end", 0.0))
        text = str(cue.get("text") or "").strip()
        if not text or c_end <= start_sec + 0.15 or c_start >= end_sec - 0.15:
            continue
        rel_s = max(0.12, c_start - start_sec)
        rel_e = min(duration_sec - 0.12, c_end - start_sec)
        if rel_e - rel_s < 0.35:
            continue
        if sliced and rel_s < sliced[-1]["end"] + 0.03:
            rel_s = sliced[-1]["end"] + 0.03
            if rel_e - rel_s < 0.30:
                continue
        sliced.append({"start": round(rel_s, 3), "end": round(rel_e, 3), "text": text})
        if len(sliced) >= max_cues:
            break
    return sliced


def _load_bold_font(size: int):
    font_candidates = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/system/fonts/Roboto-Bold.ttf",
    )
    for fp in font_candidates:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _wrap_text_lines(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    cur: list[str] = []
    for w in words:
        cand = " ".join(cur + [w])
        bbox = draw.textbbox((0, 0), cand, font=font)
        if cur and (bbox[2] - bbox[0]) > max_width:
            lines.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))
    return lines[:3]


def render_lyric_overlay_png(
    text: str,
    output_path: str,
    width: int = 1080,
    height: int = 1920,
    accent_rgb: tuple[int, int, int] = (255, 65, 130),
    is_hook_banner: bool = False,
) -> str:
    """Genera un overlay PNG RGBA trasparente ad alto contrasto nella safe zone verticale Shorts/Reels/TikTok."""
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    clean = " ".join(str(text or "").split()).upper()
    if not clean:
        img.save(output_path, "PNG")
        return output_path

    font_size = int(width * (0.046 if is_hook_banner else 0.068))
    font = _load_bold_font(font_size)
    # Margini laterali ampi (safe zone pulsanti destra TikTok/Shorts/Reels)
    max_text_w = int(width * 0.76)
    lines = _wrap_text_lines(draw, clean, font, max_text_w)

    stroke_w = max(3, int(font_size * 0.08))
    line_metrics = []
    max_line_w = 0
    total_text_h = 0
    line_gap = int(font_size * 0.24)

    for ln in lines:
        bb = draw.textbbox((0, 0), ln, font=font, stroke_width=stroke_w)
        lw = bb[2] - bb[0]
        lh = bb[3] - bb[1]
        line_metrics.append((ln, lw, lh, bb[0], bb[1]))
        max_line_w = max(max_line_w, lw)
        total_text_h += lh
    if len(lines) > 1:
        total_text_h += line_gap * (len(lines) - 1)

    pad_x = int(width * 0.042)
    pad_y = int(height * (0.015 if is_hook_banner else 0.020))
    box_w = min(int(width * 0.86), max_line_w + pad_x * 2)
    box_h = total_text_h + pad_y * 2

    # Safe zone verticale: hook banner in alto (22%), lyrics centrati (48%) sopra la UI inferiore
    center_y = int(height * (0.21 if is_hook_banner else 0.48))
    x1 = (width - box_w) // 2
    y1 = center_y - (box_h // 2)
    x2 = x1 + box_w
    y2 = y1 + box_h

    r, g, b = accent_rgb
    bg_fill = (r, g, b, 220) if is_hook_banner else (8, 10, 18, 175)
    border_col = (255, 255, 255, 240) if is_hook_banner else (r, g, b, 235)
    draw.rounded_rectangle([x1, y1, x2, y2], radius=24, fill=bg_fill, outline=border_col, width=4)

    cur_y = y1 + pad_y
    for idx, (ln, lw, lh, bx0, by0) in enumerate(line_metrics):
        tx = (width - lw) // 2 - bx0
        ty = cur_y - by0
        # Drop shadow morbido
        draw.text((tx + 4, ty + 5), ln, font=font, fill=(0, 0, 0, 210))
        # Testo nitido con bordo nero spesso (evidenziazione lieve sulla 2a riga per ritmo visivo)
        text_fill = (255, 245, 110, 255) if (not is_hook_banner and idx == 1) else (255, 255, 255, 255)
        draw.text(
            (tx, ty),
            ln,
            font=font,
            fill=text_fill,
            stroke_width=stroke_w,
            stroke_fill=(0, 0, 0, 255),
        )
        cur_y += lh + line_gap

    img.save(output_path, "PNG")
    return output_path


def build_beat_pulse_zoompan_filter(
    bpm: float,
    fps: int = 60,
    width: int = 1080,
    height: int = 1920,
    genre: str = "",
) -> str:
    """Costruisce il filtro ffmpeg zoompan sincronizzato al BPM (picco esatto a t=0 e su ogni beat)."""
    eff_bpm = max(70.0, min(200.0, float(bpm or 130.0)))
    eff_fps = max(1, int(fps))
    g_low = str(genre or "").lower()
    is_heavy_bass = any(k in g_low for k in ("phonk", "funk", "drift", "techno", "hardstyle", "trap", "drill"))
    intensity = 0.046 if is_heavy_bass else 0.028
    sharpness = 6 if is_heavy_bass else 4
    freq_hz = eff_bpm / 60.0
    z_expr = f"1+{intensity:.3f}*pow(0.5+0.5*cos(2*PI*(on/{eff_fps})*{freq_hz:.4f}),{sharpness})"
    return (
        f"zoompan=z='{z_expr}':"
        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d=1:s={int(width)}x{int(height)}:fps={eff_fps}"
    )


def _accent_for_genre(genre: str) -> tuple[int, int, int]:
    g = str(genre or "").lower()
    if any(k in g for k in ("phonk", "funk", "drift")):
        return (255, 50, 95)
    if any(k in g for k in ("techno", "hardstyle", "glitch")):
        return (160, 70, 255)
    return (0, 200, 255)


def render_retention_short_clip(
    vertical_video_path: str,
    bass_env,
    raw_start_sec: float,
    fps: int,
    output_path: str,
    *,
    song_data: dict | None = None,
    genre: str = "",
    clip_duration: float = 18.0,
    srt_path: str | None = None,
    width: int = 1080,
    height: int = 1920,
    clip_label: str = "A",
) -> dict:
    """Taglia e potenzia una clip 9:16 con downbeat-snapped loop, beat-pulse micro-zoom e lyrics bruciati."""
    bpm = extract_bpm(song_data, default_bpm=130.0)
    snapped_start, loop_dur, n_bars = snap_loop_window_to_beat(
        bass_env,
        raw_start_sec=raw_start_sec,
        bpm=bpm,
        fps=fps,
        min_dur=15.0,
        max_dur=20.0,
        target_dur=clip_duration,
    )

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    af_loop = f"afade=t=in:st=0:d=0.03,afade=t=out:st={max(0.05, loop_dur - 0.05):.3f}:d=0.05"

    arr_len = len(bass_env) if bass_env is not None else 0
    total_dur = (arr_len / float(max(1, int(fps)))) if arr_len > 0 else max(loop_dur + snapped_start, 60.0)

    cues: list[dict] = []
    if ENABLE_SHORTS_RETENTION_FX and song_data:
        timeline = build_lyric_timeline(song_data, total_duration_sec=total_dur, srt_path=srt_path)
        cues = slice_lyrics_for_clip(timeline, snapped_start, loop_dur, max_cues=10)

    # Aggiunge opzionalmente un breve hook pill iniziale (0.0-2.4s) se disponibile in song_data
    hook_text = ""
    if ENABLE_SHORTS_RETENTION_FX and isinstance(song_data, dict):
        if clip_label.upper() == "B":
            hook_text = f"PART 2 • {song_data.get('display_title') or 'DROP'}"
        else:
            hook_text = str(song_data.get("thumbnail_hook") or "").strip()
            if not hook_text and not cues:
                hook_text = str(song_data.get("display_title") or "").strip()

    accent = _accent_for_genre(genre or (song_data or {}).get("style", ""))

    if ENABLE_SHORTS_RETENTION_FX:
        try:
            with tempfile.TemporaryDirectory(prefix="short_fx_") as tmpdir:
                overlay_items: list[tuple[str, float, float]] = []
                if hook_text:
                    hp = os.path.join(tmpdir, "hook.png")
                    render_lyric_overlay_png(
                        hook_text[:34], hp, width=width, height=height, accent_rgb=accent, is_hook_banner=True
                    )
                    overlay_items.append((hp, 0.05, min(2.4, loop_dur - 0.2)))

                for i, cue in enumerate(cues):
                    lp = os.path.join(tmpdir, f"lyric_{i:02d}.png")
                    render_lyric_overlay_png(
                        cue["text"], lp, width=width, height=height, accent_rgb=accent, is_hook_banner=False
                    )
                    overlay_items.append((lp, cue["start"], cue["end"]))

                cmd = [
                    ffmpeg_exe, "-y",
                    "-ss", f"{snapped_start:.3f}",
                    "-t", f"{loop_dur:.3f}",
                    "-i", vertical_video_path,
                ]
                for png_path, _, _ in overlay_items:
                    cmd.extend(["-i", png_path])

                zp_filter = build_beat_pulse_zoompan_filter(
                    bpm, fps=fps, width=width, height=height, genre=genre or (song_data or {}).get("style", "")
                )
                fc_parts = [f"[0:v]{zp_filter},format=rgba[v0]"]
                cur_label = "v0"
                for idx, (_, t_s, t_e) in enumerate(overlay_items, start=1):
                    nxt_label = f"v{idx}"
                    fc_parts.append(
                        f"[{cur_label}][{idx}:v]overlay=0:0:enable='between(t,{t_s:.3f},{t_e:.3f})'[{nxt_label}]"
                    )
                    cur_label = nxt_label
                fc_parts.append(f"[{cur_label}]format=yuv420p[vout]")

                cmd.extend([
                    "-filter_complex", ";".join(fc_parts),
                    "-map", "[vout]",
                    "-map", "0:a?",
                    "-af", af_loop,
                    "-c:v", "libx264",
                    "-preset", "fast",
                    "-crf", "18",
                    "-pix_fmt", "yuv420p",
                    "-c:a", "aac",
                    "-b:a", "320k",
                    "-movflags", "+faststart",
                    output_path,
                ])
                _run_ffmpeg(cmd, label=f"Shorts Retention FX (Clip {clip_label})")

                print(
                    f"-> Short Clip {clip_label} Retention FX: start={snapped_start:.2f}s, "
                    f"loop={loop_dur:.2f}s ({n_bars} bar @ {bpm:.0f} BPM), lyrics={len(cues)} cue"
                )
                return {
                    "output_path": output_path,
                    "start_sec": snapped_start,
                    "duration_sec": loop_dur,
                    "bpm": bpm,
                    "bars": n_bars,
                    "lyric_cues": len(cues),
                    "fx_applied": True,
                }
        except Exception as fx_err:
            print(f"[!] Retention FX fallito su Clip {clip_label} ({fx_err}), ripiego su taglio loop pulito.")

    # Fallback sicuro: taglio pulito agganciato al downbeat con micro-rampe loop
    _run_ffmpeg(
        [
            ffmpeg_exe, "-y",
            "-ss", f"{snapped_start:.3f}",
            "-t", f"{loop_dur:.3f}",
            "-i", vertical_video_path,
            "-af", af_loop,
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "18",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "320k",
            "-movflags", "+faststart",
            output_path,
        ],
        label=f"Shorts Clean Loop Fallback (Clip {clip_label})",
    )
    return {
        "output_path": output_path,
        "start_sec": snapped_start,
        "duration_sec": loop_dur,
        "bpm": bpm,
        "bars": n_bars,
        "lyric_cues": 0,
        "fx_applied": False,
    }


# ---------------------------------------------------------------------------
# Motore Predittivo di Retention e Ottimizzazione per i Video Short
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ShortRetentionMetrics:
    """Metadati strutturali di un short verticale + retention storica osservata."""

    duration_sec: float
    transition_count: int
    visualizer_style: str
    historical_retention_rate: float


@dataclass(frozen=True)
class VideoVariantProposal:
    """Variante video proposta (durata/stile) con punteggio di retention stimato."""

    variant_id: str
    target_duration: float
    style_preset: str
    predicted_score: float


# Formati verticali standard (9:16) ammessi per le varianti generate.
_VERTICAL_PRESETS: dict[str, tuple[int, int]] = {
    "shorts": (1080, 1920),
    "reels": (1080, 1920),
    "tiktok": (1080, 1920),
}

# Durate candidate (secondi) per il test A/B dell'engagement.
_VARIANT_DURATIONS: tuple[float, ...] = (12.0, 18.0, 25.0, 35.0)

# Preset di stile visualizer disponibili per le varianti.
_STYLE_PRESETS: tuple[str, ...] = ("beat_pulse", "static", "waveform", "hybrid")


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


def _score_retention(metrics: ShortRetentionMetrics) -> float:
    """Calcolo deterministico del punteggio di retention stimato in [0, 1].

    Pesi: durata ideale ~18-25s, transizioni moderate (2-6), stile con bonus
    noto dallo storico, retention storica come ancora principale.
    """
    dur = _clamp(metrics.duration_sec, 0.0, 120.0)
    # Campana gaussiana centrata su 20s (sigma 12s): penalizza troppo corto/troppo lungo.
    dur_score = math.exp(-((dur - 20.0) ** 2) / (2.0 * 12.0 ** 2))

    trans = int(metrics.transition_count)
    if trans <= 0:
        trans_score = 0.45
    elif trans <= 6:
        trans_score = 0.6 + 0.4 * (trans / 6.0)
    else:
        trans_score = max(0.3, 1.0 - 0.08 * (trans - 6))

    style_bonus = {
        "beat_pulse": 0.10,
        "hybrid": 0.08,
        "waveform": 0.05,
        "static": 0.0,
    }.get(str(metrics.visualizer_style or "").strip().lower(), 0.02)

    hist = _clamp(metrics.historical_retention_rate, 0.0, 1.0)
    return round(_clamp(0.45 * hist + 0.30 * dur_score + 0.20 * trans_score + style_bonus, 0.0, 1.0), 4)


def analyze_short_retention(metadata: dict) -> dict:
    """Analizza i metadati di uno short e restituisce diagnosi + suggerimenti.

    Contratto: analyze_short_retention(metadata: dict) -> dict
    Nessuna I/O di rete: operazione puramente deterministica sui dati in input.
    """
    if not isinstance(metadata, dict):
        metadata = {}

    metrics = ShortRetentionMetrics(
        duration_sec=_clamp(float(metadata.get("duration_sec") or 0.0), 0.0, 600.0),
        transition_count=max(0, int(metadata.get("transition_count") or 0)),
        visualizer_style=str(metadata.get("visualizer_style") or "unknown"),
        historical_retention_rate=_clamp(float(metadata.get("historical_retention_rate") or 0.0), 0.0, 1.0),
    )

    score = _score_retention(metrics)
    strengths: list[str] = []
    weaknesses: list[str] = []
    suggestions: list[str] = []

    dur = metrics.duration_sec
    if 15.0 <= dur <= 25.0:
        strengths.append(f"Durata {dur:.1f}s nella finestra ideale 15-25s per gli short verticali.")
    elif dur < 15.0:
        weaknesses.append(f"Durata {dur:.1f}s troppo breve: rischio di hook insufficiente.")
        suggestions.append("Valuta una variante da 18s con loop agganciato al downbeat.")
    else:
        weaknesses.append(f"Durata {dur:.1f}s oltre il picco di retention (~20s).")
        suggestions.append("Prova una variante piu corta (es. 25s o 18s) per ridurre il drop-off.")

    trans = metrics.transition_count
    if 2 <= trans <= 6:
        strengths.append(f"{trans} transizioni: ritmo visivo adeguato senza affaticamento.")
    elif trans < 2:
        weaknesses.append("Poche transizioni: visualizer potenzialmente monotono.")
        suggestions.append("Aggiungi 2-4 transizioni sincronizzate al beat (preset 'beat_pulse').")
    else:
        weaknesses.append(f"{trans} transizioni eccessive: possibile affaticamento visivo.")
        suggestions.append("Riduci le transizioni sotto le 6 mantenendo solo i drop principali.")

    style = metrics.visualizer_style.strip().lower()
    if style in ("beat_pulse", "hybrid"):
        strengths.append(f"Stile visualizer '{style}' storicamente ad alta retention.")
    elif style == "static":
        weaknesses.append("Visualizer statico: engagement tipicamente inferiore.")
        suggestions.append("Migra al preset 'beat_pulse' con micro-zoom sincronizzato al BPM.")

    hist = metrics.historical_retention_rate
    if hist >= 0.6:
        strengths.append(f"Retention storica {hist:.0%} sopra la soglia di riferimento (60%).")
    elif hist < 0.4:
        weaknesses.append(f"Retention storica {hist:.0%} sotto la soglia critica (40%).")
        suggestions.append("Rinforza l'hook nei primi 2.4s con banner testuale ad alto contrasto.")

    return {
        "metrics": {
            "duration_sec": metrics.duration_sec,
            "transition_count": metrics.transition_count,
            "visualizer_style": metrics.visualizer_style,
            "historical_retention_rate": metrics.historical_retention_rate,
        },
        "predicted_score": score,
        "verdict": "ok" if score >= 0.6 else ("review" if score >= 0.4 else "weak"),
        "strengths": strengths,
        "weaknesses": weaknesses,
        "suggestions": suggestions,
    }


def generate_video_variants(video_path: str, variants_config: list) -> list[str]:
    """Genera varianti verticali 9:16 del video sorgente secondo la configurazione.

    Contratto: generate_video_variants(video_path: str, variants_config: list) -> list[str]
    Ogni elemento di variants_config e un dict opzionale con chiavi:
      - target_duration (float, default 18.0)
      - style_preset (str, uno di _STYLE_PRESETS, default 'beat_pulse')
      - format (str, uno di _VERTICAL_PRESETS, default 'shorts')
      - start_sec (float, default 0.0)
    Restituisce la lista dei percorsi dei file generati. Nessuna chiamata di rete.
    """
    if not video_path or not os.path.exists(video_path):
        raise FileNotFoundError(f"Video sorgente non trovato: {video_path}")
    if not isinstance(variants_config, list):
        variants_config = []
    if not variants_config:
        # Default deterministico: tre durate candidate sul preset di default.
        variants_config = [{"target_duration": d} for d in _VARIANT_DURATIONS[:3]]

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    out_dir = os.path.dirname(os.path.abspath(video_path))
    base_name = Path(video_path).stem
    generated: list[str] = []

    for idx, cfg in enumerate(variants_config):
        cfg = cfg if isinstance(cfg, dict) else {}
        target_dur = _clamp(float(cfg.get("target_duration") or 18.0), 3.0, 60.0)
        style_preset = str(cfg.get("style_preset") or "beat_pulse").strip().lower()
        if style_preset not in _STYLE_PRESETS:
            style_preset = "beat_pulse"
        fmt = str(cfg.get("format") or "shorts").strip().lower()
        width, height = _VERTICAL_PRESETS.get(fmt, _VERTICAL_PRESETS["shorts"])
        start_sec = max(0.0, float(cfg.get("start_sec") or 0.0))

        out_path = os.path.join(
            out_dir, f"{base_name}_variant_{idx:02d}_{style_preset}_{int(target_dur)}s.mp4"
        )

        vf = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1"
        if style_preset == "beat_pulse":
            vf += ",eq=brightness=0.02:saturation=1.08"
        elif style_preset == "waveform":
            vf += ",eq=contrast=1.06"

        cmd = [
            ffmpeg_exe, "-y",
            "-ss", f"{start_sec:.3f}",
            "-t", f"{target_dur:.3f}",
            "-i", video_path,
            "-vf", vf,
            "-af", f"afade=t=out:st={max(0.05, target_dur - 0.05):.3f}:d=0.05",
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "18",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "320k",
            "-movflags", "+faststart",
            out_path,
        ]
        _run_ffmpeg(cmd, label=f"Variante {idx} ({style_preset}, {target_dur:.0f}s)")
        generated.append(out_path)

    return generated
