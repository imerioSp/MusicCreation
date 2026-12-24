"""Comandi Telegram per le sessioni OpenCode."""

from api.webhook_constants import contents_url
import base64
import html
import json
import re
import time
import requests

PROPOSALS_FILE = "opencode_review_proposals.json"
STATE_FILE = "opencode_review_state.json"
WORKFLOW_FILE = "opencode_review.yml"
CONFLICT_WORKFLOW_FILE = "pr_conflict_resolver.yml"

_OC_PROPOSAL_ID_RE = re.compile(r"\b(oc_\d+_\d+)\b")


def _gh_read_json_with_sha(owner: str, repo: str, path: str, gh_headers: dict, default):
    url = contents_url(path, owner, repo)
    r = requests.get(url, headers=gh_headers, timeout=10)
    if r.status_code == 404:
        return default, None
    r.raise_for_status()
    payload = r.json()
    raw = base64.b64decode(payload["content"]).decode("utf-8")
    return json.loads(raw), payload.get("sha")


def _mutate_opencode_proposals(owner: str, repo: str, gh_headers: dict, mutator_fn, commit_msg: str, retries: int = 3):
    url = contents_url(PROPOSALS_FILE, owner, repo)
    for attempt in range(retries):
        items, sha = _gh_read_json_with_sha(owner, repo, PROPOSALS_FILE, gh_headers, [])
        if not isinstance(items, list):
            items = []
        result, changed = mutator_fn(items)
        if not changed:
            return result
        encoded = base64.b64encode(json.dumps(items, indent=2, ensure_ascii=False).encode("utf-8")).decode("utf-8")
        body = {"message": commit_msg, "content": encoded, "branch": "main"}
        if sha:
            body["sha"] = sha
        put_r = requests.put(url, headers=gh_headers, json=body, timeout=10)
        if put_r.status_code == 409 and attempt < retries - 1:
            time.sleep(0.5 * (attempt + 1))
            continue
        put_r.raise_for_status()
        return result
    raise RuntimeError("Conflitto persistente su opencode_review_proposals.json")


def _dispatch_opencode_workflow(owner: str, repo: str, gh_headers: dict, inputs: dict) -> tuple[bool, int]:
    url = f"https://api.github.com/repos/{owner}/{repo}/actions/workflows/{WORKFLOW_FILE}/dispatches"
    r = requests.post(url, headers=gh_headers, json={"ref": "main", "inputs": inputs}, timeout=10)
    return r.status_code == 204, r.status_code


def _apply_decision_and_dispatch(
    owner: str,
    repo: str,
    gh_headers: dict,
    proposal_id: str,
    *,
    selected_option: str = "",
    custom_instruction: str = "",
):
    def _mut(items):
        for it in items:
            if isinstance(it, dict) and str(it.get("id")) == proposal_id:
                if custom_instruction:
                    it["status"] = "approved_custom"
                    it["selected_option"] = "custom"
                    it["custom_instruction"] = custom_instruction[:1500]
                else:
                    it["status"] = "approved_option"
                    it["selected_option"] = selected_option.upper()
                return it, True
        return None, False

    prop = _mutate_opencode_proposals(
        owner,
        repo,
        gh_headers,
        _mut,
        f"OpenCode decision {proposal_id} ({'custom' if custom_instruction else selected_option}) [skip ci]",
    )
    if not prop:
        return None, False, 404

    ok, code = _dispatch_opencode_workflow(
        owner,
        repo,
        gh_headers,
        {
            "mode": "apply",
            "proposal_id": proposal_id,
            "selected_option": "custom" if custom_instruction else selected_option.upper(),
            "custom_instruction": custom_instruction[:1500],
            "notify_if_empty": "1",
        },
    )
    return prop, ok, code


def handle_review_command(arg: str, chat_id, ctx: dict) -> bool:
    """Gestisce /review (e alias /opencode): incrementale, all, status, apply <id> <testo>, o istruzione libera."""
    owner = ctx["owner"]
    repo = ctx["repo"]
    gh_headers = ctx["gh_headers"]
    tg_post = ctx["tg_post"]

    raw_arg = str(arg or "").strip()
    low_arg = raw_arg.lower()

    if low_arg in ("status", "stato"):
        state, _ = _gh_read_json_with_sha(owner, repo, STATE_FILE, gh_headers, {})
        props, _ = _gh_read_json_with_sha(owner, repo, PROPOSALS_FILE, gh_headers, [])
        pending = [p for p in (props or []) if isinstance(p, dict) and p.get("status") == "pending"]
        sha = str((state or {}).get("last_reviewed_sha") or "nessuna")[:7]
        when = str((state or {}).get("last_review_at") or "mai")[:16].replace("T", " ")
        mdl = str((state or {}).get("model_used") or "n/d")
        lines = [
            "🛠️ <b>Stato OpenCode Code Review</b>",
            f"• <b>Ultima commit revisionata:</b> <code>{html.escape(sha)}</code>",
            f"• <b>Ultima esecuzione:</b> <code>{html.escape(when)}</code> ({html.escape(str((state or {}).get('last_mode') or '-'))})",
            f"• <b>Modello free usato:</b> <code>{html.escape(mdl)}</code>",
            f"• <b>Proposte aperte in attesa di scelta:</b> <b>{len(pending)}</b>",
        ]
        for p in pending[:6]:
            lines.append(f"  ↳ <code>{html.escape(str(p.get('id')))}</code> — {html.escape(str(p.get('title', ''))[:65])}")
        lines.append("\n<i>Comandi:</i> <code>/review</code> • <code>/review pr &lt;n&gt;</code> • <code>/review &lt;istruzione&gt;</code>")
        tg_post("sendMessage", {"chat_id": chat_id, "text": "\n".join(lines), "parse_mode": "HTML"})
        return True

    if low_arg in ("conflicts", "conflitti") or low_arg.startswith(("conflicts ", "conflitti ")):
        parts = raw_arg.split(maxsplit=1)
        pr_num = parts[1].strip().lstrip("#") if len(parts) > 1 else ""
        if pr_num and not pr_num.isdigit():
            tg_post("sendMessage", {"chat_id": chat_id, "text": "ℹ️ Uso: <code>/review conflicts</code> oppure <code>/review conflicts 12</code>", "parse_mode": "HTML"})
            return True
        url = f"https://api.github.com/repos/{owner}/{repo}/actions/workflows/{CONFLICT_WORKFLOW_FILE}/dispatches"
        r = requests.post(
            url,
            headers=gh_headers,
            json={"ref": "main", "inputs": {"pr_number": pr_num, "notify_if_empty": "1", "auto_merge": "1"}},
            timeout=10,
        )
        ok, code = (r.status_code == 204), r.status_code
        target_lbl = f"PR #{html.escape(pr_num)}" if pr_num else "tutte le PR aperte"
        msg = (
            f"🔧 <b>OpenCode Conflict Resolver avviato su {target_lbl}!</b>\n"
            f"Rileverà eventuali conflitti di merge, li risolverà con il miglior modello gratuito a runtime e verificherà i test."
            if ok
            else f"❌ Errore avvio /review conflicts (HTTP {code})."
        )
        tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        return True

    if low_arg.startswith("pr "):
        pr_num = raw_arg[3:].strip().lstrip("#")
        if not pr_num.isdigit():
            tg_post("sendMessage", {"chat_id": chat_id, "text": "ℹ️ Uso: <code>/review pr 12</code>", "parse_mode": "HTML"})
            return True
        ok, code = _dispatch_opencode_workflow(
            owner, repo, gh_headers,
            {"mode": "pr", "pr_number": pr_num, "proposal_id": "", "selected_option": "", "custom_instruction": "", "notify_if_empty": "1"},
        )
        msg = (
            f"🛠️ <b>OpenCode PR Review avviata su PR #{html.escape(pr_num)}!</b>\n"
            f"Revisionerà il diff, applicherà eventuali fix direttamente sulla PR e, a test verdi, completerà il merge su <code>main</code>."
            if ok
            else f"❌ Errore avvio /review pr {pr_num} (HTTP {code})."
        )
        tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        return True

    if low_arg == "all":
        ok, code = _dispatch_opencode_workflow(
            owner, repo, gh_headers,
            {"mode": "all", "proposal_id": "", "selected_option": "", "custom_instruction": "", "notify_if_empty": "1"},
        )
        msg = (
            "🛠️ <b>OpenCode Audit Completo Avviato (<code>all</code>)!</b>\n"
            "Analizzerà l'intero repository (bug fixing, ottimizzazioni e test) con modello gratuito e invierà il report + eventuali opzioni su Telegram."
            if ok
            else f"❌ Errore avvio /review all (HTTP {code})."
        )
        tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        return True

    if low_arg.startswith("apply "):
        rest = raw_arg[6:].strip().split(maxsplit=1)
        if len(rest) < 2:
            tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": "ℹ️ Uso: <code>/review apply oc_... A</code> oppure <code>/review apply oc_... tua istruzione libera</code>",
                "parse_mode": "HTML",
            })
            return True
        pid, directive = rest[0].strip(), rest[1].strip()
        is_opt_key = len(directive) <= 2 and directive.upper() in ("A", "B", "C", "D")
        prop, ok, code = _apply_decision_and_dispatch(
            owner, repo, gh_headers, pid,
            selected_option=directive.upper() if is_opt_key else "",
            custom_instruction="" if is_opt_key else directive,
        )
        if not prop:
            msg = f"❌ Proposta <code>{html.escape(pid)}</code> non trovata."
        elif ok:
            msg = (
                f"🚀 <b>OpenCode avviato su <code>{html.escape(pid)}</code>!</b>\n"
                f"📌 Direttiva: <i>{html.escape(directive[:200])}</i>"
            )
        else:
            msg = f"❌ Errore dispatch OpenCode apply (HTTP {code})."
        tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        return True

    if not raw_arg:
        ok, code = _dispatch_opencode_workflow(
            owner, repo, gh_headers,
            {"mode": "all", "pr_number": "", "proposal_id": "", "selected_option": "", "custom_instruction": "", "notify_if_empty": "1"},
        )
        msg = (
            "🛠️ <b>OpenCode Audit Analitico avviato!</b>\n"
            "Analizzerà il repository; eventuali modifiche passeranno da <b>branch dedicato → Pull Request → review → merge su main</b>."
            if ok
            else f"❌ Errore avvio /review (HTTP {code})."
        )
        tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        return True

    # Qualsiasi altro argomento viene passato come istruzione libera diretta a OpenCode
    ok, code = _dispatch_opencode_workflow(
        owner, repo, gh_headers,
        {"mode": "custom", "proposal_id": "", "selected_option": "custom", "custom_instruction": raw_arg[:1500], "notify_if_empty": "1"},
    )
    msg = (
        f"🛠️ <b>OpenCode avviato con istruzione personalizzata!</b>\n📝 <i>{html.escape(raw_arg[:250])}</i>"
        if ok
        else f"❌ Errore avvio /review custom (HTTP {code})."
    )
    tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
    return True


def handle_opencode_callback(action: str, payload: str, call_id: str, chat_id, message_id, owner: str, repo: str, gh_headers: dict, tg_post) -> bool:
    """Gestisce i pulsanti inline oc_opt:<pid>:<key>, oc_custom:<pid> (campo aperto ForceReply) e oc_skip:<pid>."""
    if action not in ("oc_opt", "oc_custom", "oc_skip"):
        return False

    try:
        if action == "oc_custom":
            pid = payload.strip()
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Scrivi la tua istruzione libera!"})
            tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": (
                    f"✍️ <b>Campo aperto OpenCode</b> — Proposta <code>{html.escape(pid)}</code>\n"
                    f"Rispondi direttamente a questo messaggio scrivendo con quale approccio o istruzione personalizzata vuoi proseguire."
                ),
                "parse_mode": "HTML",
                "reply_markup": {
                    "force_reply": True,
                    "selective": True,
                    "input_field_placeholder": "Scrivi istruzione per OpenCode...",
                },
            })
            return True

        if action == "oc_skip":
            pid = payload.strip()
            def _mut_skip(items):
                for it in items:
                    if isinstance(it, dict) and str(it.get("id")) == pid:
                        it["status"] = "skipped"
                        return it, True
                return None, False

            prop = _mutate_opencode_proposals(owner, repo, gh_headers, _mut_skip, f"Skip OpenCode proposal {pid} [skip ci]")
            tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta ignorata." if prop else "Proposta non trovata."})
            return True

        # action == "oc_opt", payload == "<pid>:<opt_key>"
        if ":" not in payload:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Formato opzione non valido."})
            return True
        pid, opt_key = payload.rsplit(":", 1)
        prop, ok, code = _apply_decision_and_dispatch(owner, repo, gh_headers, pid.strip(), selected_option=opt_key.strip().upper())
        if not prop:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta non trovata."})
            return True
        if ok:
            tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Opzione {opt_key.upper()} avviata!"})
            tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": (
                    f"🚀 <b>OpenCode applica Opzione {html.escape(opt_key.upper())}</b> su <code>{html.escape(pid)}</code>\n"
                    f"📌 <b>{html.escape(str(prop.get('title', '')))}</b>"
                ),
                "parse_mode": "HTML",
            })
        else:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore dispatch HTTP {code}."})
        return True
    except Exception as exc:
        tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore OpenCode: {str(exc)[:140]}"})
        return True


def handle_opencode_reply_message(msg: dict, owner: str, repo: str, gh_headers: dict, tg_post, allowed_user_id: str = "") -> bool:
    """Intercetta le risposte testuali al prompt ForceReply o alla scheda proposta OpenCode (campo aperto)."""
    user_id = str((msg.get("from") or {}).get("id", "")).strip()
    allowed = str(allowed_user_id or "").strip()
    if not allowed or user_id != allowed:
        return False

    text = str(msg.get("text") or "").strip()
    if not text or text.startswith("/"):
        return False

    reply_msg = msg.get("reply_to_message")
    if not isinstance(reply_msg, dict):
        return False

    reply_text = str(reply_msg.get("text") or reply_msg.get("caption") or "")
    m = _OC_PROPOSAL_ID_RE.search(reply_text)
    if not m:
        return False

    pid = m.group(1)
    chat_id = msg["chat"]["id"]
    try:
        prop, ok, code = _apply_decision_and_dispatch(owner, repo, gh_headers, pid, custom_instruction=text)
        if not prop:
            tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Proposta <code>{html.escape(pid)}</code> non trovata.", "parse_mode": "HTML"})
            return True
        if ok:
            tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": (
                    f"🚀 <b>Istruzione personalizzata inviata a OpenCode!</b> (<code>{html.escape(pid)}</code>)\n"
                    f"📝 <i>{html.escape(text[:250])}</i>\n"
                    f"Riceverai conferma su Telegram appena completati modifiche e test."
                ),
                "parse_mode": "HTML",
            })
        else:
            tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore avvio OpenCode (HTTP {code})."})
    except Exception as exc:
        tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore istruzione OpenCode: {html.escape(str(exc)[:180])}", "parse_mode": "HTML"})
    return True
