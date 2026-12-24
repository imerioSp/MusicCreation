"""
Registro centralizzato ed evolutivo dei System Prompt per MusicCreation.

Unisce in un solo punto deterministico:
  1. Template canonico da `system_prompts.json` (JSON standard, 0 dipendenze extra)
  2. Regole globali (anti-injection, aderenza formato, anti-allucinazione)
  3. Regole apprese storicamente dai file evolutivi (`prompts.json`, `gmail_prompts.json`, ecc.)
  4. Direttive runtime adattive da `ai_quality_tracker.get_prompt_tuning_hints(...)`
  5. Contratto di output e variante selezionata
"""
from __future__ import annotations

import channels
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import ai_quality_tracker
from core_utils import load_json_safe
from state_paths import state_path

DEFAULT_REGISTRY_FILE = Path(__file__).resolve().parent / "system_prompts.json"
DEFAULT_USER_PROMPTS_FILE = Path(__file__).resolve().parent / "user_prompts.json"


class _SafeFormatMap(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _resolve_registry_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env_path = os.environ.get("SYSTEM_PROMPTS_FILE", "").strip()
    if env_path:
        return Path(env_path)
    return DEFAULT_REGISTRY_FILE


@lru_cache(maxsize=8)
def load_prompt_registry(path: str | None = None) -> dict[str, Any]:
    target = _resolve_registry_path(path)
    data = load_json_safe(str(target), {})
    return data if isinstance(data, dict) else {}


def clear_registry_cache() -> None:
    load_prompt_registry.cache_clear()
    load_user_prompts.cache_clear()


def _extract_guidelines_from_source(source_spec: dict[str, Any] | None, variables: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Legge learned_guidelines e top_examples da un file JSON evolutivo del repo."""
    if not isinstance(source_spec, dict):
        return [], []
    filename = str(source_spec.get("file") or "").strip()
    section = str(source_spec.get("section") or "").strip()
    if not filename or not section:
        return [], []

    file_path = state_path(filename)
    data = load_json_safe(file_path, {})
    if not isinstance(data, dict):
        return [], []

    node = data.get(section)
    subkey = source_spec.get("subkey")
    subkey_var = source_spec.get("subkey_var")
    if not subkey and subkey_var:
        subkey = variables.get(str(subkey_var))
    if subkey and isinstance(node, dict):
        node = node.get(str(subkey))

    rules: list[str] = []
    examples: list[str] = []
    if isinstance(node, list):
        rules = [str(x).strip() for x in node if str(x).strip()]
    elif isinstance(node, dict):
        raw_rules = node.get("learned_guidelines") or []
        raw_examples = node.get("top_examples") or []
        if isinstance(raw_rules, list):
            rules = [str(x).strip() for x in raw_rules if str(x).strip()]
        if isinstance(raw_examples, list):
            examples = [str(x).strip() for x in raw_examples if str(x).strip()]
    return rules, examples


def compose_system_prompt(
    prompt_id: str,
    *,
    variables: dict[str, Any] | None = None,
    extra_rules: list[str] | None = None,
    model_id: str = "",
    prompt_profile: str = "default",
    variant_id: str | None = None,
    include_learned: bool = True,
    include_runtime_hints: bool = True,
    registry_path: str | None = None,
    fallback_text: str = "",
) -> str:
    """Compone il system prompt unificato ed evolutivo per `prompt_id`."""
    reg = load_prompt_registry(registry_path)
    prompts_map = reg.get("prompts") if isinstance(reg.get("prompts"), dict) else {}
    spec = prompts_map.get(prompt_id) if isinstance(prompts_map.get(prompt_id), dict) else {}

    vars_map = dict(variables or {})
    raw_template = channels.render(str(spec.get("system_template") or fallback_text or "")).strip()
    rendered_base = raw_template.format_map(_SafeFormatMap(vars_map)).strip() if raw_template else ""

    parts: list[str] = []
    if rendered_base:
        parts.append(rendered_base)

    # Regole globali del registro
    global_rules = reg.get("global_rules") if isinstance(reg.get("global_rules"), list) else []
    clean_global = [str(r).strip() for r in global_rules if str(r).strip()]
    if clean_global:
        parts.append("REGOLE GLOBALI OBBLIGATORIE:\n" + "\n".join(f"- {r}" for r in clean_global))

    # Regole apprese dai file evolutivi (*_prompts.json)
    learned_lines: list[str] = []
    examples_lines: list[str] = []
    if include_learned and spec:
        for src_key in ("guidelines_source", "secondary_guidelines_source"):
            r_list, ex_list = _extract_guidelines_from_source(spec.get(src_key), vars_map)
            for r in r_list:
                if r not in learned_lines:
                    learned_lines.append(r)
            for ex in ex_list:
                if ex not in examples_lines:
                    examples_lines.append(ex)

    for er in (extra_rules or []):
        s = str(er).strip()
        if s and s not in learned_lines:
            learned_lines.append(s)

    if learned_lines:
        block = "LINEE GUIDA APPRESE DALL'ESPERIENZA (applica rigorosamente):\n" + "\n".join(
            f"- {r}" for r in learned_lines[:14]
        )
        if examples_lines:
            block += f"\nBenchmark top performanti: {', '.join(examples_lines[:6])}"
        parts.append(block)

    # Regole apprese a 0 token salvate in system_prompts.json (prompt_evolution)
    runtime_map = reg.get("learned_runtime_rules") if isinstance(reg.get("learned_runtime_rules"), dict) else {}
    rt_rules = runtime_map.get(prompt_id) or runtime_map.get(str(spec.get("task_kind") or "text")) or []
    if isinstance(rt_rules, list):
        clean_rt = [str(x).strip() for x in rt_rules if str(x).strip()]
        if clean_rt:
            parts.append("OTTIMIZZAZIONI APPRESE DA STORICO QUALITÀ:\n" + "\n".join(f"- {r}" for r in clean_rt[:5]))

    # Adattamento evolutivo runtime da ai_quality_tracker
    task_kind = str(spec.get("task_kind") or "text")
    chosen_variant = variant_id
    if include_runtime_hints and model_id:
        hints = ai_quality_tracker.get_prompt_tuning_hints(
            model_id,
            task_kind=task_kind,
            prompt_profile=prompt_profile,
        )
        directives = [str(d).strip() for d in (hints.get("extra_directives") or []) if str(d).strip()]
        if directives:
            parts.append("ADATTAMENTO RUNTIME QUALITÀ:\n" + "\n".join(f"- {d}" for d in directives))
        if chosen_variant is None:
            if hints.get("strict_json_boost"):
                chosen_variant = "strict_json"
            elif float(hints.get("budget_scale") or 1.0) < 1.0:
                chosen_variant = "compact"

    # Contratto di output e variante
    contracts = reg.get("output_contracts") if isinstance(reg.get("output_contracts"), dict) else {}
    contract_key = str(spec.get("output_contract") or "").strip()
    contract_txt = str(contracts.get(contract_key) or "").strip()
    if contract_txt:
        parts.append(f"CONTRATTO OUTPUT ({contract_key}): {contract_txt}")

    variants = reg.get("variants") if isinstance(reg.get("variants"), dict) else {}
    var_txt = str(variants.get(chosen_variant or "default") or "").strip()
    if var_txt:
        parts.append(var_txt)

    return "\n\n".join(p for p in parts if p).strip()


def list_registered_prompts(registry_path: str | None = None) -> list[str]:
    reg = load_prompt_registry(registry_path)
    prompts_map = reg.get("prompts") if isinstance(reg.get("prompts"), dict) else {}
    return sorted(str(k) for k in prompts_map.keys())


@lru_cache(maxsize=8)
def load_user_prompts(path: str | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else Path(os.environ.get("USER_PROMPTS_FILE", "").strip() or DEFAULT_USER_PROMPTS_FILE)
    data = load_json_safe(str(target), {})
    return data if isinstance(data, dict) else {}


def render_user_prompt(
    prompt_id: str,
    *,
    variables: dict[str, Any] | None = None,
    user_prompts_path: str | None = None,
    fallback_text: str = "",
) -> str:
    """Renderizza il template utente centralizzato da `user_prompts.json`."""
    reg = load_user_prompts(user_prompts_path)
    prompts_map = reg.get("prompts") if isinstance(reg.get("prompts"), dict) else {}
    spec = prompts_map.get(prompt_id) if isinstance(prompts_map.get(prompt_id), dict) else {}
    raw = channels.render(str(spec.get("user_template") or fallback_text or "")).strip()
    if not raw:
        return ""
    return raw.format_map(_SafeFormatMap(dict(variables or {}))).strip()
