"""Adattamento dei prompt al contesto della richiesta."""

import os
import re
from typing import Any

import ai_quality_tracker

_MEDIA_TASK_KINDS = {"audio", "music", "song_audio", "image", "image_gen", "media_gemini"}
_MEDIA_MODEL_TOKENS = ("lyria", "imagen", "-image", "veo", "music")
_COT_NUDGE_RE = re.compile(
    r"(?im)^.*?(?:think step[- ]by[- ]step|ragiona passo (?:dopo|per) passo).*?\n?"
)


def is_prompt_adaptation_enabled() -> bool:
    """Attivo di default in produzione; disattivabile via env PROMPT_ADAPTATION_ENABLED=0."""
    explicit = os.environ.get("PROMPT_ADAPTATION_ENABLED", "").strip().lower()
    if explicit in ("1", "true", "yes", "on"):
        return True
    if explicit in ("0", "false", "no", "off"):
        return False
    return os.environ.get("TESTING", "").strip() != "1"


def detect_model_profile(
    model_id: str,
    *,
    task_kind: str = "text",
    provider: str = "",
    context_length: int = 0,
) -> dict[str, Any]:
    """Classifica dinamicamente qualunque modello (anche appena scoperto) nel suo profilo di prompting."""
    low = str(model_id or "").strip().lower()
    t_low = str(task_kind or "text").strip().lower()
    p_low = str(provider or "").strip().lower()

    if t_low in _MEDIA_TASK_KINDS or any(tok in low for tok in _MEDIA_MODEL_TOKENS):
        prof_name = "openrouter_media" if p_low == "openrouter_free" else "gemini_media"
        return {
            "name": prof_name,
            "max_prompt_chars": 0,
            "supports_native_schema": True,
            "strip_cot_nudges": False,
            "json_temperature_cap": None,
            "api_directive": "",
            "agent_directive": "",
        }

    if p_low == "meta_muse" or low.startswith("meta/") or "muse-ember" in low:
        ctx_chars = max(250_000, int(context_length * 2.5)) if context_length else 400_000
        return {
            "name": "meta_muse",
            "max_prompt_chars": ctx_chars,
            "supports_native_schema": True,
            "strip_cot_nudges": True,
            "json_temperature_cap": 0.2,
            "api_directive": (
                "Stile risposta (Meta Muse Ember): mantieni il ragionamento interno essenziale "
                "e restituisci direttamente l'output finale pulito rispettando rigorosamente schema e lingua."
            ),
            "agent_directive": (
                "Approccio chirurgico su diff e test: applica patch minimali, verifica con i test unitari "
                "a 0 token e scrivi subito il report JSON finale."
            ),
        }

    if p_low == "gemini" or (low.startswith("gemini") and "openrouter/" not in low):
        ctx_chars = max(120_000, int(context_length * 2.5)) if context_length else 220_000
        return {
            "name": "gemini_native",
            "max_prompt_chars": ctx_chars,
            "supports_native_schema": True,
            "strip_cot_nudges": False,
            "json_temperature_cap": None,
            "api_directive": (
                "Stile risposta (Gemini): sii diretto, preciso e fedele alla lingua richiesta; "
                "evita preamboli superflui e rispetta rigorosamente lo schema di output."
            ),
            "agent_directive": "",
        }

    if any(tok in low for tok in ("deepseek-r1", "-r1", "thinking", "reasoner", "qwq", "o1-", "o3-")):
        ctx_chars = max(48_000, int(context_length * 2.2)) if context_length else 90_000
        return {
            "name": "reasoning_think",
            "max_prompt_chars": ctx_chars,
            "supports_native_schema": False,
            "strip_cot_nudges": True,
            "json_temperature_cap": 0.2,
            "api_directive": (
                "Stile risposta (modello reasoning): mantieni il ragionamento interno essenziale "
                "e restituisci SOLO la risposta finale pulita, senza esporre pensieri intermedi."
            ),
            "agent_directive": (
                "Usa ragionamento interno sintetico, applica solo fix verificati con i test "
                "e scrivi subito il report JSON finale senza testo extra."
            ),
        }

    if any(tok in low for tok in ("coder", "codestral", "devstral", "grok-code")):
        ctx_chars = max(60_000, int(context_length * 2.4)) if context_length else 120_000
        return {
            "name": "coder_specialist",
            "max_prompt_chars": ctx_chars,
            "supports_native_schema": False,
            "strip_cot_nudges": False,
            "json_temperature_cap": 0.2,
            "api_directive": (
                "Stile risposta (modello coder): privilegia precisione strutturale, correttezza sintattica "
                "e rispetto letterale di chiavi, tipi e vincoli richiesti."
            ),
            "agent_directive": (
                "Approccio diff-first: ispeziona prima i diff e i punti di chiamata reali, applica patch "
                "chirurgiche non-breaking e aggiungi test di regressione mirati."
            ),
        }

    if any(tok in low for tok in ("deepseek-v4", "glm-5", "glm-4", "ernie-5.5", "flash")):
        default_chars = 220_000 if ("deepseek-v4" in low or "glm-5" in low) else 120_000
        ctx_chars = max(80_000, int(context_length * 2.5)) if context_length else default_chars
        return {
            "name": "deepseek_glm_flash",
            "max_prompt_chars": ctx_chars,
            "supports_native_schema": False,
            "strip_cot_nudges": False,
            "json_temperature_cap": 0.25,
            "api_directive": (
                "Stile risposta (modello Flash ad ampio contesto): risposta completa ma compatta, "
                "rispetta rigorosamente formato, lingua e vincoli senza testo introduttivo."
            ),
            "agent_directive": (
                "Sfrutta l'ampio contesto per verificare dipendenze e test collegati prima di modificare; "
                "mantieni gli interventi mirati e concludi rapidamente con report JSON valido."
            ),
        }

    if any(tok in low for tok in ("big-pickle", "flint", "beam", "mini", "lite", "7b", "8b", "12b", "14b", "26b", "40b")):
        ctx_chars = min(65_000, max(24_000, int(context_length * 1.8))) if context_length else 36_000
        return {
            "name": "compact_stealth",
            "max_prompt_chars": ctx_chars,
            "supports_native_schema": False,
            "strip_cot_nudges": False,
            "json_temperature_cap": 0.2,
            "api_directive": (
                "Stile risposta (modello compatto): segui i requisiti uno per uno in modo conciso, "
                "evita divagazioni e rispetta esattamente il formato richiesto."
            ),
            "agent_directive": (
                "Budget rapido/compatto: ispeziona al massimo 3-4 file essenziali, applica solo fix "
                "chirurgici ad alta confidenza, esegui i test e scrivi subito il report JSON."
            ),
        }

    # Open-weights general purpose (Nemotron Ultra, Gemma 4, Llama 3.3, openrouter/free, nuovi modelli)
    ctx_chars = max(48_000, int(context_length * 2.2)) if context_length else 96_000
    return {
        "name": "open_weights_general",
        "max_prompt_chars": ctx_chars,
        "supports_native_schema": False,
        "strip_cot_nudges": False,
        "json_temperature_cap": 0.2,
        "api_directive": (
            "Stile risposta: rispetta rigorosamente lingua, struttura e vincoli richiesti; "
            "non aggiungere commenti fuori formato."
        ),
        "agent_directive": (
            "Segui le fasi in ordine: analisi mirata, modifica pulita, esecuzione test unitari, "
            "scrittura del report JSON esatto senza markdown."
        ),
    }


def fit_text_to_budget(text: str, max_chars: int) -> tuple[str, bool]:
    """Compatta il testo solo se supera il budget del modello, preservando testa (contesto) e coda (vincoli/schema).

    Garantisce sempre ``len(output) <= max_chars`` anche per budget molto piccoli, dove il
    marker di compattazione non lascerebbe spazio sufficiente per testa e coda.
    """
    s = str(text or "")
    if max_chars <= 0 or len(s) <= max_chars:
        return s, False

    marker = "\n\n... [contenuto intermedio compattato automaticamente per il budget contesto del modello] ...\n\n"
    # Budget troppo piccolo per head + marker + tail: tronca in modo sicuro con ellissi.
    if max_chars <= len(marker) + 2:
        if max_chars == 1:
            return "…", True
        return s[: max_chars - 1].rstrip() + "…", True

    usable = max_chars - len(marker)
    head_len = int(usable * 0.65)
    tail_len = max(0, usable - head_len)
    if tail_len <= 0:
        return s[: max_chars - 1].rstrip() + "…", True
    return s[:head_len].rstrip() + marker + s[-tail_len:].lstrip(), True


def _adapt_user_content(user_content: Any, *, max_chars: int, strip_cot: bool) -> tuple[Any, bool]:
    if isinstance(user_content, str):
        txt = _COT_NUDGE_RE.sub("", user_content) if strip_cot else user_content
        return fit_text_to_budget(txt, max_chars)

    if isinstance(user_content, list):
        trimmed_any = False
        text_indices = [i for i, p in enumerate(user_content) if isinstance(p, dict) and p.get("type") == "text"]
        per_part_budget = int(max_chars / max(1, len(text_indices))) if max_chars > 0 else 0
        out = []
        for part in user_content:
            if isinstance(part, dict) and part.get("type") == "text":
                t = str(part.get("text") or "")
                if strip_cot:
                    t = _COT_NUDGE_RE.sub("", t)
                t_fit, did_trim = fit_text_to_budget(t, per_part_budget)
                trimmed_any = trimmed_any or did_trim
                out.append({**part, "text": t_fit})
            else:
                out.append(part)
        return out, trimmed_any

    return user_content, False


def adapt_api_prompt(
    model_id: str,
    *,
    system_instruction: str = "",
    user_content: Any = "",
    wants_json: bool = False,
    task_kind: str = "text",
    provider: str = "openrouter_free",
    context_length: int = 0,
    temperature: float | None = None,
) -> dict[str, Any]:
    """
    Adatta a runtime system_instruction, user_content e temperature per il modello specifico selezionato.
    Non altera mai prompt di generazione audio/canzoni o immagini (`gemini_media`).
    """
    profile = detect_model_profile(
        model_id, task_kind=task_kind, provider=provider, context_length=context_length
    )
    if profile["name"] in ("gemini_media", "openrouter_media"):
        return {
            "profile": profile["name"],
            "system_instruction": system_instruction,
            "user_content": user_content,
            "temperature": temperature,
            "trimmed": False,
        }

    sys_parts = []
    if system_instruction and str(system_instruction).strip():
        s_clean = str(system_instruction).strip()
        if profile["strip_cot_nudges"]:
            s_clean = _COT_NUDGE_RE.sub("", s_clean).strip()
        sys_parts.append(s_clean)

    if profile["api_directive"]:
        sys_parts.append(profile["api_directive"])

    existing_sys_blob = "\n".join(sys_parts)
    if wants_json and not profile["supports_native_schema"]:
        if "CONTRATTO OUTPUT (strict_json)" not in existing_sys_blob and "OGGETTO JSON VALIDO" not in existing_sys_blob.upper():
            sys_parts.append(
                "VINCOLO FORMATO: restituisci un singolo payload JSON sintatticamente valido, "
                "senza blocchi ```json, senza note prima o dopo."
            )

    tuning = ai_quality_tracker.get_prompt_tuning_hints(model_id, task_kind, profile["name"])
    for extra_dir in tuning.get("extra_directives") or []:
        if extra_dir not in existing_sys_blob:
            sys_parts.append(extra_dir)
            existing_sys_blob += "\n" + extra_dir

    raw_budget = int(profile["max_prompt_chars"] or 0)
    scaled_budget = int(raw_budget * float(tuning.get("budget_scale") or 1.0)) if raw_budget > 0 else 0
    adapted_user, trimmed = _adapt_user_content(
        user_content,
        max_chars=scaled_budget,
        strip_cot=bool(profile["strip_cot_nudges"]),
    )

    adapted_temp = temperature
    cap = profile["json_temperature_cap"]
    if tuning.get("temperature_cap") is not None:
        cap = float(tuning["temperature_cap"]) if cap is None else min(float(cap), float(tuning["temperature_cap"]))
    if wants_json and cap is not None:
        adapted_temp = cap if adapted_temp is None else min(float(adapted_temp), float(cap))

    return {
        "profile": profile["name"],
        "system_instruction": "\n\n".join(p for p in sys_parts if p),
        "user_content": adapted_user,
        "temperature": adapted_temp,
        "trimmed": trimmed,
    }


def adapt_opencode_agent_prompt(
    model_id: str,
    prompt: str,
    *,
    effective_mode: str = "pr",
    context_length: int = 0,
) -> tuple[str, str]:
    """
    Adatta a runtime il prompt dell'agente OpenCode CLI al modello specifico che sta per girare
    (invocato a ogni tentativo della catena di fallback).
    Ritorna: (adapted_prompt, profile_name).
    """
    profile = detect_model_profile(
        model_id, task_kind="code_review", provider="opencode", context_length=context_length
    )
    base_prompt = _COT_NUDGE_RE.sub("", str(prompt or "")) if profile["strip_cot_nudges"] else str(prompt or "")

    mode_notes = {
        "pr": "Focus stretto sui soli file modificati dalla PR; non fare refactoring fuori perimetro.",
        "conflict_resolution": "Priorità assoluta: zero marker <<<<<<< / ======= / >>>>>>> residui e sintassi valida preservando entrambi i branch.",
        "pr_fix": "Isola la causa esatta del blocco CI/merge e applica la correzione minima verificata dai test.",
        "self_heal": "Ripara solo i test o il codice rotto dall'ultima modifica senza introdurre nuovi cambiamenti.",
        "all": "Audit codice + verifica struttura file: segnala o semplifica file orfani/micro-moduli preservando gli entrypoint workflow/Vercel e rispettando il budget di tempo.",
    }
    mode_hint = mode_notes.get(str(effective_mode or "").lower(), "")

    header_lines = [
        f"[ADATTAMENTO RUNTIME MODELLO: {model_id} | profilo={profile['name']} | mode={effective_mode}]",
    ]
    if profile["agent_directive"]:
        header_lines.append(f"- Direttiva modello: {profile['agent_directive']}")
    if mode_hint:
        header_lines.append(f"- Focus operativo: {mode_hint}")

    tuning = ai_quality_tracker.get_prompt_tuning_hints(model_id, "code_review", profile["name"])
    for extra_dir in tuning.get("extra_directives") or []:
        header_lines.append(f"- {extra_dir}")

    header = "\n".join(header_lines) + "\n\n"
    raw_agent_budget = int(profile["max_prompt_chars"] or 90_000)
    scaled_agent_budget = int(raw_agent_budget * float(tuning.get("budget_scale") or 1.0))
    max_body = max(4000, scaled_agent_budget - len(header))
    fitted_body, _ = fit_text_to_budget(base_prompt, max_body)
    return header + fitted_body, profile["name"]
