import copy
from datetime import datetime, timezone
import json
import os
import re
import time
from typing import Dict, List, Optional

from google import genai
from google.genai import types
import ai_config
from core_utils import atomic_write_json
from pydantic import BaseModel, Field, field_validator
import requests

TEXT_MODEL = os.environ.get("EVOLUTION_TEXT_MODEL", "gemini-3.8-flash")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

META_KEYS = {"previous_snapshot", "version", "last_updated", "top_examples"}
_AI_CUE_PARENS_RE = re.compile(
    r"\(\s*(?:regia|cue|voce|voice|intro|outro|beat|drop|sfx|spoken|whisper|synth|fade)\b[^()]*\)",
    re.IGNORECASE,
)


class GuidelineSection(BaseModel):
    key: str = Field(description="Nome esatto della chiave di sezione presente in ATTUALI.")
    rules: List[str] = Field(description="Lista di regole operative brevi (max 6 regole, <=150 char ciascuna).")


class EvolvedGuidelines(BaseModel):
    sections: List[GuidelineSection] = Field(
        description="Lista di sezioni aggiornate, una per ciascuna chiave presente in ATTUALI."
    )
    change_summary: str = Field(
        description="Sintesi in 2 righe in italiano delle migliorie introdotte."
    )

    @field_validator("sections", mode="before")
    @classmethod
    def _coerce_sections_dict(cls, value):
        if isinstance(value, dict):
            return [{"key": str(k), "rules": list(v or [])} for k, v in value.items()]
        return value

    def sections_map(self) -> Dict[str, List[str]]:
        out: Dict[str, List[str]] = {}
        for item in self.sections or []:
            if isinstance(item, GuidelineSection):
                out[item.key] = list(item.rules)
            elif isinstance(item, dict) and item.get("key"):
                out[str(item["key"])] = list(item.get("rules") or [])
        return out



def load_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, data):
    atomic_write_json(path, data)


def _days_since_update(raw_ts: str) -> float:
    if not raw_ts or str(raw_ts).strip().lower() == "init":
        return 999.0
    s = str(raw_ts).strip()
    for fmt in (None, "%Y-%m-%d %H:%M UTC", "%Y-%m-%d"):
        try:
            if fmt is None:
                dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            else:
                dt = datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0)
        except Exception:
            continue
    return 999.0


def clean_rule_list(rules, max_items: int = 6, max_len: int = 150) -> List[str]:
    out: List[str] = []
    seen = set()
    for r in rules or []:
        s = _AI_CUE_PARENS_RE.sub("", str(r or ""))
        s = re.sub(r"\s+", " ", s).strip()
        if not s:
            continue
        clipped = s[:max_len].rstrip(" ,;")
        key = clipped.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(clipped)
        if len(out) >= max_items:
            break
    return out


def _extract_flat_sections(node: dict, prefix: str = "") -> Dict[str, List[str]]:
    """Appiattisce ricorsivamente le liste di regole preservando la gerarchia reale del file JSON."""
    result: Dict[str, List[str]] = {}
    if not isinstance(node, dict):
        return result
    for k, v in node.items():
        if k in META_KEYS:
            continue
        full_k = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, list) and all(isinstance(x, str) for x in v):
            result[full_k] = clean_rule_list(v)
        elif isinstance(v, dict):
            result.update(_extract_flat_sections(v, full_k))
    return result


def _reconstruct_nested(original_node: dict, flat_updates: Dict[str, List[str]], prefix: str = "") -> dict:
    """Ricompone la struttura originale preservando chiavi annidate e top_examples."""
    if not isinstance(original_node, dict):
        return {}
    out = {}
    for k, v in original_node.items():
        if k in META_KEYS:
            out[k] = copy.deepcopy(v)
            continue
        full_k = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, list) and all(isinstance(x, str) for x in v):
            out[k] = clean_rule_list(flat_updates.get(full_k, v))
        elif isinstance(v, dict):
            out[k] = _reconstruct_nested(v, flat_updates, full_k)
        else:
            out[k] = copy.deepcopy(v)
    return out


def check_and_apply_rollback(cfg: dict, scores_by_version: Dict[int, List[float]], drop_threshold: float = 10.0) -> Optional[str]:
    """Ripristina previous_snapshot se la media della versione corrente cala oltre drop_threshold."""
    if not isinstance(cfg, dict):
        return None
    snap = cfg.get("previous_snapshot")
    if not isinstance(snap, dict):
        return None
    cur_ver = int(cfg.get("version") or 1)
    prev_ver = int(snap.get("version") or (cur_ver - 1))
    cur_scores = scores_by_version.get(cur_ver) or []
    prev_scores = scores_by_version.get(prev_ver) or []
    if len(cur_scores) < 3 or len(prev_scores) < 3:
        return None
    avg_cur = sum(cur_scores) / len(cur_scores)
    avg_prev = sum(prev_scores) / len(prev_scores)
    if avg_cur < avg_prev - drop_threshold:
        if "guidelines" in snap and isinstance(snap["guidelines"], dict):
            cfg["guidelines"] = copy.deepcopy(snap["guidelines"])
        else:
            for k, v in snap.items():
                if k not in ("version", "last_updated", "previous_snapshot"):
                    cfg[k] = copy.deepcopy(v)
        cfg["version"] = cur_ver + 1
        cfg["last_updated"] = datetime.now(timezone.utc).isoformat()
        cfg["previous_snapshot"] = None
        return f"⏪ Rollback prompt (v{cur_ver} {avg_cur:+.1f} vs v{prev_ver} {avg_prev:+.1f})"
    return None


def _build_compact_signals(domain: str) -> dict:
    """Estrae solo sintesi compatte (pochi record, campi essenziali) per minimizzare i token."""
    signals = {"domain": domain, "wins": [], "losses": [], "approved_titles": [], "rejected_reasons": []}

    if domain in ("music", "social"):
        hist = load_json("history.json", [])
        if isinstance(hist, list):
            scored = []
            for h in hist:
                if not isinstance(h, dict):
                    continue
                st = h.get("status")
                title = str(h.get("title") or "")[:50]
                ch = str(h.get("channel") or "")[:24]
                if st == "approved":
                    signals["approved_titles"].append(f"{ch}:{title}")
                elif st == "rejected":
                    signals["rejected_reasons"].append(f"{ch}:{title}")
                yt_stats = h.get("yt_stats") or {}
                if isinstance(yt_stats, dict) and "score" in yt_stats:
                    scored.append((float(yt_stats.get("score") or 0), f"{ch}:{title} ({yt_stats.get('score')})"))
            scored.sort(key=lambda x: x[0], reverse=True)
            signals["wins"] = [x[1] for x in scored[:4]]
            signals["losses"] = [x[1] for x in scored[-4:]] if len(scored) > 4 else []

    if domain == "social":
        soc_props = load_json("social_audit_proposals.json", [])
        if isinstance(soc_props, list):
            verified_first = sorted(
                [p for p in soc_props if isinstance(p, dict)],
                key=lambda x: (bool(x.get("published_verified")), int(x.get("seo_delta") or 0)),
                reverse=True,
            )
            for p in verified_first:
                plat = p.get("platform", "")
                ch = p.get("channel", "")
                hook = ((p.get("proposed") or {}).get("hook_preview") or "")[:55]
                if p.get("status") in ("applied", "approved_copy_sent", "approved") and len(signals["wins"]) < 6:
                    delta = int(p.get("seo_delta") or 0)
                    tag = f"+{delta}SEO" if delta > 0 else "ok"
                    ver = "✓pub" if p.get("published_verified") else "app"
                    signals["wins"].append(f"{ch}/{plat}[{ver},{tag}]: {hook}")
                elif p.get("status") == "rejected" and len(signals["losses"]) < 5:
                    why = ((p.get("proposed") or {}).get("rationale") or "")[:65]
                    signals["losses"].append(f"{ch}/{plat}: {why}")

    if domain == "yt_audit":
        yt_hist = load_json("yt_audit_history.json", [])
        if isinstance(yt_hist, list):
            evals = [h for h in yt_hist if isinstance(h, dict) and h.get("evaluated") and "delta_vpd_pct" in h]
            evals.sort(key=lambda x: float(x.get("delta_vpd_pct") or 0), reverse=True)
            signals["wins"] = [f"{e.get('channel')}:{e.get('video_id')} ({float(e.get('delta_vpd_pct')):+.1f}%)" for e in evals[:4]]
            signals["losses"] = [f"{e.get('channel')}:{e.get('video_id')} ({float(e.get('delta_vpd_pct')):+.1f}%)" for e in evals[-4:]] if len(evals) > 4 else []
        yt_props = load_json("yt_audit_proposals.json", [])
        if isinstance(yt_props, list):
            for p in reversed(yt_props):
                if not isinstance(p, dict):
                    continue
                nt = ((p.get("proposed") or {}).get("new_title") or "")[:55]
                if str(p.get("status") or "").startswith("applied") and len(signals["approved_titles"]) < 5:
                    signals["approved_titles"].append(nt)
                elif p.get("status") == "rejected" and len(signals["rejected_reasons"]) < 5:
                    signals["rejected_reasons"].append(f"{nt} — {((p.get('proposed') or {}).get('rationale') or '')[:60]}")

    if domain == "gmail":
        cur_hist = load_json("curators_history.json", [])
        if isinstance(cur_hist, list):
            for c in reversed(cur_hist):
                if not isinstance(c, dict):
                    continue
                out = c.get("reply_outcome")
                lbl = f"{c.get('artist', '')}:{c.get('playlist_name') or c.get('to_email', '')}"[:55]
                if out in ("positive_added", "needs_assets") and len(signals["wins"]) < 5:
                    signals["wins"].append(f"crm_{out}:{lbl}")
                elif out in ("rejected", "paid_pitch_scam") and len(signals["losses"]) < 5:
                    signals["losses"].append(f"crm_{out}:{lbl}")
        mails = load_json("pending_emails.json", [])
        if isinstance(mails, list):
            for m in reversed(mails):
                if not isinstance(m, dict):
                    continue
                subj = str(m.get("subject") or "")[:55]
                if m.get("status") in ("approved", "sent") and len(signals["approved_titles"]) < 5:
                    signals["approved_titles"].append(subj)
                elif m.get("status") in ("rejected", "discarded") and len(signals["rejected_reasons"]) < 5:
                    signals["rejected_reasons"].append(subj)
        unsubs = load_json("pending_unsubscribes.json", [])
        if isinstance(unsubs, list):
            for u in reversed(unsubs):
                if not isinstance(u, dict):
                    continue
                snd = str(u.get("sender_name") or u.get("sender_email") or "")[:35]
                if u.get("status") in ("unsubscribed", "manual_link_sent") and len(signals["approved_titles"]) < 6:
                    signals["approved_titles"].append(f"unsub:{snd}")
                elif u.get("status") == "kept" and len(signals["rejected_reasons"]) < 6:
                    signals["rejected_reasons"].append(f"keep:{snd}")

    signals["approved_titles"] = signals["approved_titles"][-5:]
    signals["rejected_reasons"] = signals["rejected_reasons"][-5:]
    return signals


def evolve_prompt_file(
    domain: str,
    prompt_path: str,
    min_signals: int = 2,
    force: bool = False,
    cooldown_days: float = 0.0,
) -> str:
    """Evolve in modo incrementale un file di prompt JSON con rollback automatico e risparmio token."""
    cfg = load_json(prompt_path, None)
    if not isinstance(cfg, dict):
        return f"⏭️ {prompt_path}: file non presente o non valido."

    cfg.setdefault("version", 1)
    if not force and cooldown_days > 0 and _days_since_update(cfg.get("last_updated", "")) < cooldown_days:
        return f"⏭️ {prompt_path} (v{cfg['version']}): già aggiornato negli ultimi {int(cooldown_days)} giorni."

    signals = _build_compact_signals(domain)

    scores_by_ver: Dict[int, List[float]] = {}
    if domain == "yt_audit":
        for h in load_json("yt_audit_history.json", []):
            if isinstance(h, dict) and h.get("evaluated") and "delta_vpd_pct" in h:
                v_num = int(h.get("prompt_version") or 1)
                scores_by_ver.setdefault(v_num, []).append(float(h["delta_vpd_pct"]))
    rb_msg = check_and_apply_rollback(cfg, scores_by_ver)
    if rb_msg:
        save_json(prompt_path, cfg)
        return f"{rb_msg} su {prompt_path}"

    total_sig = (
        len(signals["wins"])
        + len(signals["losses"])
        + len(signals["approved_titles"])
        + len(signals["rejected_reasons"])
    )
    if not force and total_sig < min_signals:
        return f"⏭️ {prompt_path} (v{cfg['version']}): segnali insufficienti ({total_sig}/{min_signals})."

    api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
    if not api_key:
        return f"⚠️ {prompt_path}: GOOGLE_API_KEY non impostata."

    uses_guidelines_wrapper = isinstance(cfg.get("guidelines"), dict)
    target_root = cfg["guidelines"] if uses_guidelines_wrapper else cfg
    flat_current = _extract_flat_sections(target_root)
    if not flat_current:
        return f"⏭️ {prompt_path}: nessuna sezione regole trovata."

    prompt = (
        f'Sei un Prompt Optimization Engineer per un sistema musicale AI. Migliora le linee guida "{domain}" usando i segnali reali.\n'
        f'ATTUALI:{json.dumps(flat_current, ensure_ascii=False, separators=(",", ":"))}\n'
        f'SEGNALI:{json.dumps(signals, ensure_ascii=False, separators=(",", ":"))}\n'
        'REGOLE: 1) Restituisci ogni sezione come oggetto {key, rules} mantenendo esattamente le stesse chiavi presenti in ATTUALI. '
        '2) Max 6 regole concrete e brevi (<=150 char, zero markdown) per sezione. '
        '3) Rafforza wins/approved e riduci pattern presenti in losses/rejected.'
    )

    client = genai.Client(api_key=api_key)
    last_err = None
    upd: Optional[EvolvedGuidelines] = None
    for attempt in range(3):
        try:
            resp = ai_config.smart_generate_content(client, 
                model=TEXT_MODEL,
                contents=prompt,
                config=ai_config.build_genai_config(
                    system_instruction="Prompt Optimization Engineer musicale AI. Restituisci esclusivamente JSON valido conforme allo schema.",
                    response_schema=EvolvedGuidelines,
                    temperature=0.25,
                    thinking_budget=0,
                ),
            )
            upd = resp.parsed if resp.parsed is not None else EvolvedGuidelines.model_validate_json(resp.text)
            break
        except Exception as exc:
            last_err = exc
            if attempt < 2:
                time.sleep(3 * (attempt + 1))

    if upd is None:
        return f"❌ {prompt_path}: errore evoluzione ({str(last_err)[:120]})."

    cur_ver = int(cfg.get("version") or 1)
    if uses_guidelines_wrapper:
        cfg["previous_snapshot"] = {
            "version": cur_ver,
            "guidelines": copy.deepcopy(cfg["guidelines"]),
        }
        cfg["guidelines"] = _reconstruct_nested(cfg["guidelines"], upd.sections_map())
    else:
        snapshot = {k: copy.deepcopy(v) for k, v in cfg.items() if k != "previous_snapshot"}
        rebuilt = _reconstruct_nested(snapshot, upd.sections_map())
        cfg.clear()
        cfg.update(rebuilt)
        cfg["previous_snapshot"] = snapshot

    cfg["version"] = cur_ver + 1
    cfg["last_updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    save_json(prompt_path, cfg)
    return f"✅ {prompt_path} → <b>v{cfg['version']}</b>: {upd.change_summary}"


def evolve_all_domains(force: bool = False) -> List[str]:
    targets = [
        ("music", "prompts.json", 2, 5.0),
        ("social", "social_audit_prompts.json", 2, 5.0),
        ("yt_audit", "yt_audit_prompts.json", 2, 5.0),
        ("gmail", "gmail_prompts.json", 2, 5.0),
    ]
    results = [
        evolve_prompt_file(dom, path, min_sig, force=force, cooldown_days=cd)
        for dom, path, min_sig, cd in targets
    ]
    try:
        import smart_scheduler as ss
        results.append(ss.adapt_schedule_profile())
    except Exception as exc:
        results.append(f"⚠️ scheduler_profile.json: adattamento saltato ({str(exc)[:100]}).")
    return results


def _notify_telegram(lines: List[str]):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    if not any(ln.startswith(("✅", "⏪")) for ln in lines):
        return
    text = "🧬 <b>Auto-Evoluzione Flussi &amp; Orari</b>\n\n" + "\n".join(lines)
    try:
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json={"chat_id": TELEGRAM_CHAT_ID, "text": text[:3900], "parse_mode": "HTML"},
            timeout=15,
        )
    except Exception as e:
        print(f"[!] Errore notifica Telegram prompt_evolution: {e}")


if __name__ == "__main__":
    force_flag = os.environ.get("EVOLVE_FORCE", "").strip().lower() in ("1", "true", "yes")
    res_lines = evolve_all_domains(force=force_flag)
    for line in res_lines:
        print(line)
    _notify_telegram(res_lines)
