#!/usr/bin/env python3
"""CLI minimale per generare un'immagine con Cloudflare FLUX (Workers AI).

Uso:
    python scripts/generate_image.py "copertina phonk, neon" --out cover.png
    python scripts/generate_image.py "poster minimale" --model @cf/black-forest-labs/flux-1-schnell

Credenziali da ambiente (mai in chat o nel codice):
    CLOUDFLARE_API_TOKEN / CLOUDFLARE_API_KEY
    CLOUDFLARE_ACCOUNT_ID (oppure CLOUDFLARE_AI_BASE_URL)
    CLOUDFLARE_IMAGE_MODEL (default @cf/black-forest-labs/flux-1-schnell)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import free_ai_router as far


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Genera un'immagine con Cloudflare FLUX")
    parser.add_argument("prompt", help="Descrizione dell'immagine")
    parser.add_argument("--out", help="File di output (estensione dedotta dal MIME se assente)")
    parser.add_argument("--model", default="", help="Model ID Cloudflare (default da CLOUDFLARE_IMAGE_MODEL)")
    parser.add_argument("--timeout", type=int, default=0, help="Timeout in secondi")
    args = parser.parse_args(argv)

    if not far.is_cloudflare_image_enabled():
        print(
            "Cloudflare non configurato: servono CLOUDFLARE_API_TOKEN e CLOUDFLARE_ACCOUNT_ID "
            "(o CLOUDFLARE_AI_BASE_URL).",
            file=sys.stderr,
        )
        return 2

    try:
        resp = far.generate_image(args.prompt, model_id=args.model, timeout=args.timeout)
    except Exception as exc:
        print(f"Generazione immagine fallita: {str(exc)[:200]}", file=sys.stderr)
        return 1

    raw = b""
    mime = ""
    candidates = getattr(resp, "candidates", None) or []
    if candidates:
        parts = getattr(getattr(candidates[0], "content", None), "parts", None) or []
        inline = getattr(parts[0], "inline_data", None) if parts else None
        if inline is not None:
            raw, mime = inline.data or b"", inline.mime_type or ""
    ext = {"image/jpeg": ".jpg", "image/webp": ".webp"}.get(mime, ".png")
    if not raw:
        print("Generazione immagine fallita: nessun dato immagine nella risposta", file=sys.stderr)
        return 1
    if args.out:
        out = Path(args.out)
        if not out.suffix:
            out = out.with_suffix(ext)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(raw)
        print(f"Immagine salvata: {out} ({len(raw)} byte, {resp.model_used})")
    else:
        print(f"Immagine generata: {len(raw)} byte, {mime}, {resp.model_used}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
