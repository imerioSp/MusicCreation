from pathlib import Path
import datetime
import html
import json
import os
import re
import time
import requests
import trend_sources
from core_utils import atomic_write_json
from state_paths import state_path
from usage_tracker import RunUsageTracker
from google import genai
from google.genai import types
import ai_config
import prompt_registry
from ai.fewshot import build_fewshot_block
from ai.retry import call_with_retry

GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY", "").strip()
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
HISTORY_FILE = state_path("history.json")
PROMPTS_FILE = state_path("prompts.json")

client = ai_config.get_genai_client(api_key=GOOGLE_API_KEY) if GOOGLE_API_KEY else None
_USAGE = RunUsageTracker("generate_ideas.py")


def load_history():
    if not os.path.exists(HISTORY_FILE):
        return []
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_history(history):
    atomic_write_json(HISTORY_FILE, history)


def parse_json_response(text):
    """Estrae in modo deterministico il primo array JSON valido (immune a parentesi [1]/[Chorus] esterne)."""
    raw = str(text or "").strip()
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", raw, re.IGNORECASE)
    candidates = [fenced.group(1).strip(), raw] if fenced else [raw]

    decoder = json.JSONDecoder()
    for cand in candidates:
        if not cand:
            continue
        try:
            parsed = json.loads(cand)
            if isinstance(parsed, list):
                return parsed
            if isinstance(parsed, dict) and isinstance(parsed.get("ideas"), list):
                return parsed["ideas"]
        except Exception:
            pass
        for m in re.finditer(r"\[", cand):
            try:
                obj, _end = decoder.raw_decode(cand[m.start():])
                if isinstance(obj, list) and (not obj or all(isinstance(x, dict) for x in obj)):
                    return obj
            except Exception:
                continue
    return json.loads(raw)


def _call_with_retry(fn, retries=3, delays=(2, 5, 10)):
    return call_with_retry(
        fn,
        retries=retries,
        delays=delays,
        on_retry=lambda a, r, w, e: print(f"[!] Tentativo {a + 1}/{r} fallito: {e}. Riprovo tra {w}s..."),
        error_message="Operazione fallita dopo {retries} tentativi: {error}",
    )



def _load_learned_idea_rule_items() -> list[str]:
    if not os.path.exists(PROMPTS_FILE):
        return []
    try:
        with open(PROMPTS_FILE, "r", encoding="utf-8") as f:
            rules = json.load(f).get("ideas", {}).get("learned_guidelines", [])
        if not isinstance(rules, list):
            return []
        return [str(r).strip() for r in rules if str(r).strip()]
    except Exception:
        return []


def load_learned_idea_rules():
    rules = _load_learned_idea_rule_items()
    if not rules:
        return ""
    return "\nLINEE GUIDA APPRESE DALLE PERFORMANCE PASSATE:\n" + "\n".join(f"- {r}" for r in rules) + "\n"

def build_7day_research_addendum(
    days: int | None = None,
    exclude_titles: list[str] | None = None,
) -> tuple[str, dict]:
    """Raccoglie i segnali live degli ultimi 7 giorni (IT, EU, US) filtrando i temi gia' usati."""
    win_days = int(days or os.environ.get("TREND_WINDOW_DAYS", "7") or 7)
    bundle = trend_sources.collect_7day_trends(days=win_days)
    dossier = trend_sources.format_trends_dossier(bundle, exclude_titles=exclude_titles)
    addendum = (
        "\n\n=== VINCOLO RICERCA ACCURATA — SOLE ULTIME 7 GIORNATE ===\n"
        f"{dossier}\n\n"
        "REQUISITI AGGIUNTIVI PER OGNI OGGETTO JSON RESTITUITO:\n"
        f'- "trend_window": "{bundle["start_date"]}..{bundle["end_date"]}"\n'
        '- "platforms": lista delle piattaforme dove il trend/meme è esploso negli ultimi 7 giorni '
        '(scegli tra "YouTube", "TikTok", "Spotify", "Apple Music")\n'
        '- "regions": lista delle aree geografiche interessate (scegli tra "Italia", "Europa", "USA")\n'
        '- "evidence": 1 frase concisa con il segnale concreto degli ultimi 7 giorni '
        "(es. posizione chart, suono TikTok in salita, meme/clip virale della settimana)\n"
        "Verifica tramite Google Search che ogni idea sia realmente in trend negli ultimi 7 giorni "
        "su YouTube, TikTok, Spotify o Apple Music in Italia, Europa o USA.\n"
    )
    return addendum, bundle


def validate_and_normalize_ideas(raw_ideas, bundle: dict | None = None) -> list[dict]:
    """Normalizza e valida le idee restituite dal modello garantendo campi essenziali coerenti."""
    if not isinstance(raw_ideas, list):
        return []
    default_window = ""
    if isinstance(bundle, dict) and bundle.get("start_date") and bundle.get("end_date"):
        default_window = f"{bundle['start_date']}..{bundle['end_date']}"

    valid_platforms = {"YouTube", "TikTok", "Spotify", "Apple Music"}
    valid_regions = {"Italia", "Europa", "USA"}
    normalized: list[dict] = []

    for idx, item in enumerate(raw_ideas[:5]):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        prompt_val = str(item.get("prompt") or "").strip()
        if not title or not prompt_val:
            continue
        clean = dict(item)
        clean["title"] = title
        clean["prompt"] = prompt_val
        clean["channel"] = str(item.get("channel") or ("ItPhonk" if idx == 0 else "spim ai project")).strip()
        prio = str(item.get("priority") or "MEDIA").strip().upper()
        clean["priority"] = prio if prio in ("ALTA", "MEDIA", "BASSA") else "MEDIA"
        clean["genre"] = str(item.get("genre") or "Pop / Dance").strip()
        clean["market"] = str(item.get("market") or "Italian").strip()
        clean["summary"] = str(item.get("summary") or "").strip()
        if default_window and not clean.get("trend_window"):
            clean["trend_window"] = default_window
        raw_plats = item.get("platforms") if isinstance(item.get("platforms"), list) else []
        clean["platforms"] = [p for p in raw_plats if p in valid_platforms] or raw_plats[:4]
        raw_regs = item.get("regions") if isinstance(item.get("regions"), list) else []
        clean["regions"] = [r for r in raw_regs if r in valid_regions] or raw_regs[:3]
        clean["evidence"] = str(item.get("evidence") or "").strip()[:240]
        normalized.append(clean)
    return normalized


def generate_new_ideas(history):
    # get() difensivo: le voci di history.json possono essere parziali o corrotte
    # e non devono far fallire l'intera generazione con un KeyError.
    entries = [h for h in history if isinstance(h, dict)]
    approved = [
        f"{h.get('channel', '')} - {h.get('title', '')} ({h.get('genre', '')})"
        for h in entries if h.get("status") == "approved"
    ][-12:]
    rejected = [
        f"{h.get('channel', '')} - {h.get('title', '')} ({h.get('genre', '')})"
        for h in entries if h.get("status") == "rejected"
    ][-12:]
    all_titles = list(dict.fromkeys(str(h.get("title", "")).strip() for h in entries if h.get("title")))[-60:]

    prompt = f"""
Data odierna: {datetime.date.today().isoformat()}.
Fai un'analisi di mercato dei trend più cercati su YouTube, TikTok, Spotify e Apple Music (Italia, Europa, USA) nelle sole ultime 7 giornate, calibrata sui formati più performanti dei progetti AI "spim ai project" e "ItPhonk", strutturata in 3 blocchi operativi:

1) SPOTIFY & YOUTUBE — ITPHONK (Canale Phonk/Funk) — Benchmark vincente: "Ciao sono Enrico Papi Funk":
   - PRIORITÀ MASSIMA: tormentoni TV italiani, frasi cult, clip virali e meme italiani trasformabili in tracce Brazilian Funk / Italian Phonk con hook vocale riconoscibile nei primi 3 secondi e forte conversione da TikTok/Shorts a Spotify.
   - SECONDO FILONE: slang e meme globali Gen-Z/TikTok adatti a Funk/Phonk (es. trend vocali brevi e ripetitivi).
   - TERZO FILONE: Drift Phonk / Brazilian Phonk strumentale (~140-150 BPM) legato a lanci gaming, auto, anime e cinema.
   Indica il gancio vocale/concept, BPM/stile (Funk vs Drift Phonk), titolo SEO esatto (es. "[Nome Meme] Funk / Phonk") e priorità.

2) SPOTIFY — SPIM AI PROJECT (Canale Generalista Meme & Trends) — Benchmark vincente: "Chicken Potato":
   - PRIORITÀ MASSIMA: meme assurdi, tormentoni food/nonsense/brainrot e catchphrase virali semplicissime e ripetitive (internazionali o italiane) trasformabili in brani brevi, ultra-orecchiabili (Dance/EDM/Hard Techno/Glitchcore/Eurodance) con titolo identico alla query cercata dagli utenti su TikTok e Spotify.
   - Evita trend già coperti nel catalogo, segnala la finestra temporale residua e il potenziale di superare rapidamente i 1.000 ascolti organici.

3) YOUTUBE — TRADUZIONI MULTILINGUA (spim ai project) — Benchmark vincente: "Sigma Boy" in IT e CS:
   - Individua canzoni virali e hit emergenti (soprattutto pop/dance/TikTok hit non anglofone o con ritornelli immediati) da tradurre e adattare con AI in italiano (IT), ceco (CS), spagnolo (ES), inglese (EN), tedesco (DE) e francese (FR).
   - Valuta la saturazione per ciascuna lingua dando massima priorità a italiano e ceco e segnalando eventuali mercati europei bonus a bassissima concorrenza (es. albanese, greco, polacco). Proponi titolo SEO multilingua e abbinamento Short + video completo.

MEMORIA STORICA (rispettala rigorosamente):
- Titoli/temi già usati (NON RIPETERLI): {json.dumps(all_titles, ensure_ascii=False, separators=(",", ":"))}
- Idee APPROVATE dall'utente (segui questo stile/vibe): {json.dumps(approved, ensure_ascii=False, separators=(",", ":"))}
- Idee SCARTATE dall'utente (evita questo stile): {json.dumps(rejected, ensure_ascii=False, separators=(",", ":"))}

Restituisci ESCLUSIVAMENTE un array JSON valido con ESATTAMENTE 3 oggetti (uno per blocco: 1 per ItPhonk, 1 per spim ai project, 1 per Traduzioni Multilingua).
Ogni oggetto deve avere queste chiavi esatte:
- "channel": "ItPhonk" oppure "spim ai project" oppure "spim ai project (Traduzioni)"
- "priority": "ALTA" | "MEDIA" | "BASSA"
- "title": titolo SEO esatto proposto
- "summary": analisi sintetica in italiano (gancio vocale/concept, BPM, finestra temporale o saturazione lingue/mercati bonus e strategia Short+video)
- "prompt": prompt musicale dettagliato in inglese pronto per la generazione della traccia
- "genre": genere musicale (per ItPhonk includi sempre la parola "Phonk", es. "Brazilian Phonk / Funk"; per spim ai project es. "Eurodance / Meme Dance" o "Pop / Dance")
- "market": lingua o dialetto/mercato principale (es. "Italian", "Czech", "English")
"""
    _hist_titles = [str(h.get('title', '')) for h in (history or []) if isinstance(h, dict)]
    _addendum_7d, _bundle_7d = build_7day_research_addendum(exclude_titles=_hist_titles)
    _fewshot_ideas = build_fewshot_block(history_items=entries)
    if _fewshot_ideas and _fewshot_ideas not in prompt:
        prompt = prompt + "\n\n" + _fewshot_ideas
    if _addendum_7d not in prompt:
        prompt = prompt + _addendum_7d

    def _run():
        sys_ideas = prompt_registry.compose_system_prompt(
            "generate_ideas.daily_trends",
            model_id=ai_config.TEXT_MODEL,
            include_learned=False,
            extra_rules=_load_learned_idea_rule_items(),
        )
        resp = ai_config.smart_generate_content(
            client,
            model=ai_config.TEXT_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=sys_ideas,
                tools=[{"google_search": {}}],
            ),
            task_kind="ideas",
        )
        _USAGE.record_response(
            ai_config.resolve_used_model(resp, ai_config.TEXT_MODEL),
            resp,
            extra_kind="text",
            search_grounded=True,
        )
        return parse_json_response(resp.text)

    return validate_and_normalize_ideas(_call_with_retry(_run), _bundle_7d)


def is_translation_idea(idea):
    channel = str(idea.get("channel") or "").lower()
    return "traduz" in channel or "translat" in channel


def build_idea_reply_markup(idea):
    idea_id = str(idea.get("id", ""))
    if is_translation_idea(idea):
        return {
            "inline_keyboard": [
                [
                    {"text": "🤖 Notifica Grok", "callback_data": f"approve_grok:{idea_id}"},
                    {"text": "⚡ Crea Autonomamente", "callback_data": f"approve_auto:{idea_id}"},
                ],
                [
                    {"text": "❌ Scarta", "callback_data": f"reject:{idea_id}"},
                ],
            ]
        }
    return {
        "inline_keyboard": [[
            {"text": "✅ Approva e Genera", "callback_data": f"approve:{idea_id}"},
            {"text": "❌ Scarta", "callback_data": f"reject:{idea_id}"},
        ]]
    }


def send_to_telegram(idea):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    channel = str(idea.get("channel", "AI Music"))
    priority = str(idea.get("priority", "MEDIA"))
    emoji = "🔥" if "itphonk" in channel.lower() else ("🌍" if "traduzioni" in channel.lower() else "🎵")

    extra_lines = []
    platforms = idea.get("platforms") or []
    regions = idea.get("regions") or []
    platforms_txt = ", ".join(str(p) for p in platforms) if isinstance(platforms, (list, tuple)) else str(platforms)
    regions_txt = ", ".join(str(r) for r in regions) if isinstance(regions, (list, tuple)) else str(regions)
    if platforms_txt or regions_txt:
        meta = []
        if platforms_txt:
            meta.append(f"<b>Piattaforme (7gg):</b> {html.escape(platforms_txt)}")
        if regions_txt:
            meta.append(f"<b>Aree:</b> {html.escape(regions_txt)}")
        extra_lines.append(" | ".join(meta) + "\n")
    evidence = str(idea.get("evidence", "") or "").strip()
    if evidence:
        extra_lines.append(f"<b>Segnale 7gg:</b> {html.escape(evidence[:180])}\n")

    text = (
        f"{emoji} <b>{html.escape(channel)}</b> | Priorità: <b>{html.escape(priority)}</b>\n\n"
        f"<b>Titolo SEO:</b> {html.escape(str(idea['title']))}\n"
        f"<b>Genere:</b> {html.escape(str(idea['genre']))} | <b>Mercato:</b> {html.escape(str(idea['market']))}\n"
        + "".join(extra_lines)
        + "\n"
        f"{html.escape(str(idea['summary']))}\n\n"
        f"<i>Prompt:</i> <code>{html.escape(str(idea['prompt'])[:250])}...</code>"
    )
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text[:3900],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": build_idea_reply_markup(idea)
    }
    r = requests.post(url, json=payload, timeout=15)
    r.raise_for_status()


def _write_json_atomic(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def save_idea_incremental(
    idea: dict,
    *,
    history_file: str | Path | None = None,
) -> dict:
    """Salva o aggiorna immediatamente una singola idea in history.json."""
    if not isinstance(idea, dict):
        return {}
    target = Path(history_file or globals().get("HISTORY_FILE", "history.json"))
    items: list = []
    if target.is_file():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                items = [x for x in raw if isinstance(x, dict)]
        except Exception:
            items = []

    rec = dict(idea)
    rec.setdefault("status", "proposed")
    iid = str(rec.get("id") or "").strip()
    title = str(rec.get("title") or "").strip().lower()

    idx_match = -1
    for i, cur in enumerate(items):
        if iid and str(cur.get("id") or "").strip() == iid:
            idx_match = i
            break
        if title and str(cur.get("title") or "").strip().lower() == title and str(cur.get("status") or "") == "proposed":
            idx_match = i
            break

    if idx_match >= 0:
        merged = dict(items[idx_match])
        merged.update(rec)
        items[idx_match] = merged
        rec = merged
    else:
        items.append(rec)

    _write_json_atomic(target, items)
    return rec


def main():
    history = load_history()
    new_ideas = generate_new_ideas(history)
    ts = int(time.time())

    for idx, idea in enumerate(new_ideas, start=1):
        idea["id"] = f"{ts}_{idx}"
        idea["status"] = "proposed"
        send_to_telegram(idea)
        save_idea_incremental(idea)
        history.append(idea)

    save_history(history)
    print(f"Inviate {len(new_ideas)} idee su Telegram e salvate in {HISTORY_FILE}.")
    _USAGE.log_and_persist()


if __name__ == "__main__":
    main()
