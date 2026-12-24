"""Estrazione deterministica di 2 few-shot top + 1 anti-esempio da history.json (0 token AI)."""
from __future__ import annotations

import channels
from pathlib import Path
from typing import Any

from core_utils import load_json_safe
from state_paths import state_path


def _channel_matches(item: dict[str, Any], channel_key: str) -> bool:
    ch_flt = str(channel_key or "").strip().lower()
    if not ch_flt:
        return True
    raw = str(item.get("channel") or item.get("artist") or "").strip().lower()
    if ch_flt == "channel_b":
        return channels.is_b(raw)
    if ch_flt == "traduzioni":
        return "traduz" in raw or "translat" in raw
    if ch_flt == "channel_a":
        return not channels.is_b(raw)
    return ch_flt in raw


def _score_of(item: dict[str, Any]) -> float:
    yt = item.get("yt_stats") if isinstance(item.get("yt_stats"), dict) else {}
    try:
        base = float(yt.get("score") or 0.0)
    except (TypeError, ValueError):
        base = 0.0
    if str(item.get("quality_rating") or "").lower() == "top":
        base += 50.0
    return base


def _format_example(item: dict[str, Any]) -> str:
    title = str(item.get("title") or "").strip()[:70]
    genre = str(item.get("genre") or "").strip()[:32]
    hook = str(item.get("thumbnail_hook") or "").strip()[:28]
    bpm = item.get("bpm")
    parts = [f'"{title}"']
    if genre:
        parts.append(genre)
    if bpm:
        parts.append(f"{bpm} BPM")
    if hook:
        parts.append(f"hook={hook}")
    return " | ".join(parts)


def build_fewshot_block(
    *,
    channel_key: str = "",
    history_items: list[Any] | None = None,
    history_path: str | Path | None = None,
    max_positive: int = 2,
    max_negative: int = 1,
) -> str:
    """Restituisce un blocco compatto con 2 few-shot reali top + 1 anti-esempio da history.json."""
    if history_items is None:
        hp = str(history_path) if history_path is not None else state_path("history.json")
        raw = load_json_safe(hp, [])
        items = raw if isinstance(raw, list) else []
    else:
        items = list(history_items)

    valid = [x for x in items if isinstance(x, dict) and str(x.get("title") or "").strip()]
    scoped = [x for x in valid if _channel_matches(x, channel_key)] or valid

    positives = [
        x for x in scoped
        if str(x.get("quality_rating") or "").lower() == "top"
        or (isinstance(x.get("yt_stats"), dict) and float(x["yt_stats"].get("score") or 0.0) > 0)
    ]
    positives.sort(key=_score_of, reverse=True)
    top_pick = positives[:max_positive]

    negatives = [
        x for x in reversed(scoped)
        if str(x.get("quality_rating") or "").lower() == "low"
        or str(x.get("status") or "").lower() == "rejected"
    ]
    # Priorità a quelli esplicitamente votati quality_rating == "low"
    negatives.sort(key=lambda x: 1 if str(x.get("quality_rating") or "").lower() == "low" else 0, reverse=True)
    anti_pick = negatives[:max_negative]

    lines: list[str] = []
    if top_pick:
        lines.append("ESEMPI VINCENTI REALI DEL CATALOGO (replica energia, chiarezza e formato):")
        for item in top_pick:
            lines.append(f"  + {_format_example(item)}")
    if anti_pick:
        lines.append("ANTI-ESEMPIO DA EVITARE (bassa qualità o scartato):")
        for item in anti_pick:
            lines.append(f"  - {_format_example(item)}")
    return "\n".join(lines)
