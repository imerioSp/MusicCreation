"""
Smoke test live opt-in per il router AI di MusicCreation.
NON gira dentro `unittest discover -s tests` (che resta garantito a 0 token AI).

Usa la cascata dei modelli free (OpenRouter Free / OpenCode Free).
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import free_ai_router as far


class _SmokeSchema:
    def __init__(self, status: str, bpm: int):
        self.status = status
        self.bpm = bpm

    @classmethod
    def model_json_schema(cls) -> dict:
        return {
            "type": "object",
            "properties": {
                "status": {"type": "string"},
                "bpm": {"type": "integer"},
            },
            "required": ["status", "bpm"],
        }

    @classmethod
    def model_validate_json(cls, raw: str):
        data = json.loads(raw)
        return cls(status=str(data["status"]), bpm=int(data["bpm"]))


def configure_smoke_env() -> dict[str, str | None]:
    """Configura l'ambiente per usare la cascata dei modelli free."""
    keys = ("FREE_AI_ROUTER_ENABLED", "TESTING")
    prev = {k: os.environ.get(k) for k in keys}
    os.environ["TESTING"] = "0"
    os.environ["FREE_AI_ROUTER_ENABLED"] = "1"
    return prev


def restore_smoke_env(prev: dict[str, str | None]) -> None:
    for k, v in prev.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def run_smoke_test() -> dict:
    prev = configure_smoke_env()
    try:
        far.clear_provider_circuits()
        t0 = time.monotonic()

        def _no_gemini_fallback():
            raise RuntimeError("Fallback su Gemini disabilitato nello smoke test (nessun provider target disponibile).")

        resp_txt, model_txt = far.generate_with_free_cascade(
            _no_gemini_fallback,
            model="gemini-3.1-flash-lite",
            contents="Rispondi con una sola parola: OK",
            task_kind="triage",
            prefer_free=True,
        )
        if not (getattr(resp_txt, "text", "") or "").strip():
            raise RuntimeError("Probe testo vuoto.")

        resp_json, model_json = far.generate_with_free_cascade(
            _no_gemini_fallback,
            model="gemini-3.1-flash-lite",
            contents='Restituisci JSON con status="ok" e bpm=145.',
            config={"response_schema": _SmokeSchema, "temperature": 0.1},
            task_kind="triage",
            prefer_free=True,
        )
        parsed = getattr(resp_json, "parsed", None)
        if parsed is None or int(getattr(parsed, "bpm", 0)) != 145:
            raise RuntimeError(f"Probe JSON non valido: {getattr(resp_json, 'text', '')[:120]}")

        elapsed = round(time.monotonic() - t0, 2)
        return {
            "ok": True,
            "mode": "free",
            "text_model": model_txt,
            "json_model": model_json,
            "elapsed_s": elapsed,
        }
    finally:
        restore_smoke_env(prev)


def main() -> int:
    res = run_smoke_test()
    print(
        f"✅ [AI Smoke Test] mode={res['mode']} | text={res['text_model']} "
        f"| json={res['json_model']} | {res['elapsed_s']}s"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
