"""
Smoke test live opt-in per il router AI di MusicCreation.
NON gira dentro `unittest discover -s tests` (che resta garantito a 0 token AI).

Controllato dalla variabile ad hoc:
  - AI_TEST_USE_META_MUSE=1 -> testa Meta Muse Ember 1.1 (`meta/muse-ember-1.1`)
  - AI_TEST_USE_META_MUSE=0 -> switcha sulla cascata modelli free (OpenRouter Free / OpenCode Free)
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


def is_meta_muse_test_mode() -> bool:
    return os.environ.get("AI_TEST_USE_META_MUSE", "0").strip().lower() in ("1", "true", "yes", "on")


def configure_smoke_env(use_meta_muse: bool) -> dict[str, str | None]:
    """Configura l'ambiente per usare Meta Muse (1) oppure forzare i modelli free (0)."""
    keys = ("META_MUSE_ENABLED", "FREE_AI_ROUTER_ENABLED", "TESTING")
    prev = {k: os.environ.get(k) for k in keys}
    os.environ["TESTING"] = "0"
    if use_meta_muse:
        os.environ["META_MUSE_ENABLED"] = "1"
        os.environ["FREE_AI_ROUTER_ENABLED"] = "1"
    else:
        os.environ["META_MUSE_ENABLED"] = "0"
        os.environ["FREE_AI_ROUTER_ENABLED"] = "1"
    return prev


def restore_smoke_env(prev: dict[str, str | None]) -> None:
    for k, v in prev.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def run_smoke_test(*, use_meta_muse: bool | None = None) -> dict:
    mode_meta = is_meta_muse_test_mode() if use_meta_muse is None else bool(use_meta_muse)
    if mode_meta and not far.get_meta_muse_api_key():
        raise RuntimeError("AI_TEST_USE_META_MUSE=1 ma META_MUSE_API_KEY non è configurata.")

    prev = configure_smoke_env(mode_meta)
    try:
        far.clear_provider_circuits()
        t0 = time.monotonic()

        def _no_gemini_fallback():
            raise RuntimeError("Fallback su Gemini disabilitato nello smoke test (nessun provider target disponibile).")

        resp_txt, model_txt = far.generate_with_free_cascade(
            _no_gemini_fallback,
            model="gemini-3.8-flash",
            contents="Rispondi con una sola parola: OK",
            task_kind="triage",
            prefer_free=True,
        )
        if not (getattr(resp_txt, "text", "") or "").strip():
            raise RuntimeError("Probe testo vuoto.")

        resp_json, model_json = far.generate_with_free_cascade(
            _no_gemini_fallback,
            model="gemini-3.8-flash",
            contents='Restituisci JSON con status="ok" e bpm=145.',
            config={"response_schema": _SmokeSchema, "temperature": 0.1},
            task_kind="triage",
            prefer_free=True,
        )
        parsed = getattr(resp_json, "parsed", None)
        if parsed is None or int(getattr(parsed, "bpm", 0)) != 145:
            raise RuntimeError(f"Probe JSON non valido: {getattr(resp_json, 'text', '')[:120]}")

        if mode_meta and not str(model_json).startswith("meta/"):
            raise RuntimeError(f"Atteso modello meta/* con AI_TEST_USE_META_MUSE=1, ottenuto: {model_json}")
        if (not mode_meta) and str(model_json).startswith("meta/"):
            raise RuntimeError(f"Atteso modello free con AI_TEST_USE_META_MUSE=0, ottenuto: {model_json}")

        elapsed = round(time.monotonic() - t0, 2)
        return {
            "ok": True,
            "mode": "meta_muse" if mode_meta else "free",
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
