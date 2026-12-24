"""Controllo dello stato delle pull request in attesa di merge."""

import html
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import opencode_reviewer as ocr
import pr_conflict_resolver as pcr
from core_utils import atomic_write_json, load_json_safe
from scripts.merge_state_json import merge_opencode_state

PR_NUMBER = os.environ.get("PR_NUMBER", "").strip()
NOTIFY_IF_EMPTY = os.environ.get("NOTIFY_IF_EMPTY", "0").strip().lower() in ("1", "true", "yes")
try:
    MAX_PRS_PER_RUN = max(1, int(os.environ.get("MAX_WATCH_PRS_PER_RUN", "10")))
except ValueError:
    MAX_PRS_PER_RUN = 10


def list_pending_prs(target_pr_number: str = "") -> list[dict]:
    """Recupera le Pull Request aperte non-draft/non-fork e aggiorna eventuali stati UNKNOWN."""
    fields = "number,state,title,headRefName,baseRefName,mergeable,mergeStateStatus,url,isDraft,isCrossRepository,statusCheckRollup"
    if target_pr_number:
        proc = ocr._run_cmd(["gh", "pr", "view", str(target_pr_number), "--json", fields], timeout=30)
        if proc.returncode != 0:
            return []
        try:
            item = json.loads(proc.stdout or "{}")
            prs = [item] if isinstance(item, dict) and item.get("number") else []
        except Exception:
            return []
    else:
        proc = ocr._run_cmd(["gh", "pr", "list", "--state", "open", "--limit", "30", "--json", fields], timeout=30)
        if proc.returncode != 0:
            return []
        try:
            prs = json.loads(proc.stdout or "[]")
            if not isinstance(prs, list):
                prs = []
        except Exception:
            return []

    out: list[dict] = []
    for pr in prs:
        if not isinstance(pr, dict):
            continue
        if pr.get("isDraft") or pr.get("isCrossRepository"):
            continue
        if str(pr.get("state") or "OPEN").upper() != "OPEN":
            continue
        num = str(pr.get("number") or "").strip()
        if not num.isdigit():
            continue

        mergeable = str(pr.get("mergeable") or "").upper()
        m_state = str(pr.get("mergeStateStatus") or "").upper()
        if mergeable == "UNKNOWN" or m_state == "UNKNOWN":
            v_proc = ocr._run_cmd(["gh", "pr", "view", num, "--json", "mergeable,mergeStateStatus,statusCheckRollup"], timeout=25)
            if v_proc.returncode == 0:
                try:
                    v_data = json.loads(v_proc.stdout or "{}")
                    mergeable = str(v_data.get("mergeable") or mergeable).upper()
                    m_state = str(v_data.get("mergeStateStatus") or m_state).upper()
                    if v_data.get("statusCheckRollup") is not None:
                        pr["statusCheckRollup"] = v_data["statusCheckRollup"]
                except Exception:
                    pass

        pr["mergeable"] = mergeable
        pr["mergeStateStatus"] = m_state
        out.append(pr)

    return out[:MAX_PRS_PER_RUN]


def collect_pr_diagnostic_context(pr: dict, blocker_reason: str = "") -> tuple[str, list[str]]:
    """Raccoglie diff PR, check falliti e dettagli di blocco per l'agente OpenCode."""
    pr_num = str(pr.get("number") or "")
    base_ref = str(pr.get("baseRefName") or "main")
    pr_diff, code_files = ocr.build_pr_diff_context(base_ref=base_ref, pr_number=pr_num)

    failed_checks: list[str] = []
    for chk in pr.get("statusCheckRollup") or []:
        if not isinstance(chk, dict):
            continue
        name = str(chk.get("name") or chk.get("context") or "check").strip()
        status = str(chk.get("status") or chk.get("state") or "").upper()
        concl = str(chk.get("conclusion") or "").upper()
        if concl in ("FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE") or status in ("FAILURE", "ERROR"):
            failed_checks.append(f"{name} ({concl or status})")

    extra = [
        f"STATO PR #{pr_num}: mergeable={pr.get('mergeable')}, mergeStateStatus={pr.get('mergeStateStatus')}",
        f"MOTIVO BLOCCO MERGE: {blocker_reason or 'check o policy non superati'}",
    ]
    if failed_checks:
        extra.append("CHECK FALLITI:\n- " + "\n- ".join(failed_checks))
    if pr_diff:
        extra.append(pr_diff)
    return "\n\n".join(extra), code_files


def build_pr_problem_fix_prompt(pr: dict, diag_context: str) -> str:
    """Costruisce il prompt per far tentare a OpenCode (modello free) una fix mirata sul branch della PR."""
    pr_num = pr.get("number", "?")
    head_ref = pr.get("headRefName", "")
    base_ref = pr.get("baseRefName", "main")
    return (
        f"Sei un Senior Staff Python & DevOps Engineer. La Pull Request #{pr_num} "
        f"(`{head_ref}` -> `{base_ref}`) è in attesa di merge ma presenta un problema.\n\n"
        f"{diag_context}\n\n"
        "COMPITI:\n"
        "1. Analizza la causa del problema (bug di codice, test rotti, configurazione workflow/JSON o sintassi).\n"
        "2. Se è risolvibile in sicurezza tramite modifica al codice o ai test, APPLICA LA SOLUZIONE DIRETTAMENTE sul branch della PR.\n"
        "3. Se il problema dipende da fattori esterni/permessi/configurazione GitHub o non è risolvibile con certezza senza rischi, NON fare modifiche azzardate: spiega chiaramente in `manual_action_steps` cosa deve fare l'utente.\n"
        "4. Esegui `TESTING=1 OPENCODE_LLM_ROUTER=0 python3 -m unittest discover -s tests` prima di concludere.\n"
        "5. NON eseguire `git commit`, `git push` o `gh pr`.\n"
        f"6. Scrivi `{ocr.REPORT_FILE}` con JSON valido:\n"
        "{\n"
        '  "summary_it": "Sintesi chiara in italiano",\n'
        '  "applied_fixes": ["fix applicati"],\n'
        '  "tests_reviewed": "esito test",\n'
        '  "resolved_automatically": true,\n'
        '  "problem_explanation_it": "Spiegazione precisa del problema se non risolto o se richiede intervento",\n'
        '  "manual_action_steps": ["Passo 1 dettagliato per l\'utente", "Passo 2 dettagliato per l\'utente"],\n'
        '  "decision_proposals": []\n'
        "}"
    )


def parse_problem_resolution_report(stdout_text: str = "") -> dict:
    """Estrae dal report OpenCode anche eventuale diagnosi e passaggi manuali dettagliati."""
    base = ocr.parse_review_report(stdout_text)
    raw = None
    if os.path.exists(ocr.REPORT_FILE):
        try:
            raw = json.loads(Path(ocr.REPORT_FILE).read_text(encoding="utf-8"))
        except Exception:
            raw = None
    if raw is None and stdout_text:
        m = re.search(r"\{[\s\S]*\"summary_it\"[\s\S]*\}", stdout_text)
        if m:
            try:
                raw = json.loads(m.group(0))
            except Exception:
                raw = None
    if not isinstance(raw, dict):
        raw = {}

    raw_steps = raw.get("manual_action_steps")
    if isinstance(raw_steps, str):
        raw_steps = [raw_steps]
    elif not isinstance(raw_steps, list):
        raw_steps = []
    steps = [str(s).strip()[:240] for s in raw_steps if str(s).strip()][:8]
    prob_exp = str(raw.get("problem_explanation_it") or "").strip()[:450]
    auto_ok = bool(raw.get("resolved_automatically", False))
    return {
        **base,
        "resolved_automatically": auto_ok,
        "problem_explanation_it": prob_exp,
        "manual_action_steps": steps,
    }


def build_default_manual_guide(pr: dict, reason: str, extra_steps: list[str] | None = None) -> list[str]:
    """Costruisce una guida pratica dettagliata quando la PR richiede intervento umano."""
    pr_num = str(pr.get("number") or "?")
    head_ref = str(pr.get("headRefName") or "")
    base_ref = str(pr.get("baseRefName") or "main")
    steps = list(extra_steps or [])
    if not steps:
        low = reason.lower()
        if "check ci falliti" in low or "test" in low:
            steps = [
                f"Apri la PR #{pr_num} su GitHub → scheda Checks e leggi l'errore esatto del workflow fallito.",
                f"In locale su Termux esegui: git checkout {head_ref} && git fetch origin {base_ref} && git merge origin/{base_ref}",
                "Lancia: TESTING=1 OPENCODE_LLM_ROUTER=0 python3 -m unittest discover -s tests -v",
                f"Correggi l'errore evidenziato, committa e pusha su origin/{head_ref}, poi rilancia il controllo PR.",
            ]
        elif "permission" in low or "403" in low or "protected" in low or "review" in low:
            steps = [
                "Controlla su GitHub → Settings → Actions → General → Workflow permissions che 'Read and write permissions' sia attivo.",
                f"Verifica eventuali branch protection rules o required reviews su '{base_ref}' che bloccano il merge della PR #{pr_num}.",
                f"Se necessario, esegui il merge manuale della PR #{pr_num} da GitHub o da locale su '{base_ref}'.",
            ]
        else:
            steps = [
                f"Apri la PR #{pr_num} su GitHub e controlla lo stato del branch '{head_ref}' verso '{base_ref}'.",
                f"In locale esegui: git checkout {head_ref} && git pull origin {head_ref} && TESTING=1 OPENCODE_LLM_ROUTER=0 python3 -m unittest discover -s tests",
                "Risolvi l'anomalia segnalata sopra, pusha il branch e riprova il merge.",
            ]
    return steps[:8]


def attempt_opencode_problem_fix(
    pr: dict,
    blocker_reason: str,
    state: dict,
    opencode_bin: str,
    avail_models: list[str],
) -> dict:
    """
    Prova a risolvere il problema della PR tramite modello gratuito di OpenCode sul branch della PR.
    Ritorna dizionario con: fixed (bool), merged (bool), explanation (str), manual_steps (list[str]), used_model (str).
    """
    pr_num = str(pr.get("number") or "")
    head_ref = str(pr.get("headRefName") or "")
    base_ref = str(pr.get("baseRefName") or "main")

    f_proc = ocr._run_cmd(["git", "fetch", "origin", base_ref, head_ref], timeout=60)
    if f_proc.returncode != 0:
        err = f"git fetch fallito: {(f_proc.stderr or f_proc.stdout).strip()[:200]}"
        return {"fixed": False, "merged": False, "explanation": err, "manual_steps": build_default_manual_guide(pr, err), "used_model": ""}

    co_proc = ocr._run_cmd(["git", "checkout", "-B", head_ref, f"origin/{head_ref}"], timeout=30)
    if co_proc.returncode != 0:
        err = f"git checkout fallito: {(co_proc.stderr or co_proc.stdout).strip()[:200]}"
        return {"fixed": False, "merged": False, "explanation": err, "manual_steps": build_default_manual_guide(pr, err), "used_model": ""}

    diag_ctx, code_files = collect_pr_diagnostic_context(pr, blocker_reason=blocker_reason)
    models, reason = ocr.select_best_models_runtime(
        avail_models,
        effective_mode="pr",
        context_chars=len(diag_ctx),
        context_summary=f"Fix problema PR #{pr_num}: {blocker_reason[:120]}",
        state=state,
    )
    print(f"🧠 [PR Watcher #{pr_num}] Modelli per diagnosi/fix ({reason}): {', '.join(models[:6])}")

    prompt = build_pr_problem_fix_prompt(pr, diag_ctx)
    ok_run, used_model, stdout_txt, run_dur = ocr.run_opencode_with_fallback(prompt, models, opencode_bin, state=state, effective_mode="pr_fix")
    if not ok_run:
        ocr.rollback_working_tree_code()
        err = f"OpenCode non riuscito su PR #{pr_num}: {stdout_txt[:220]}"
        return {"fixed": False, "merged": False, "explanation": err, "manual_steps": build_default_manual_guide(pr, err), "used_model": ""}

    parsed = parse_problem_resolution_report(stdout_txt)
    ocr._cleanup_report_file()

    files_to_check = sorted(set(code_files or []) | set(ocr.get_modified_code_files()))
    leftover = pcr.find_remaining_conflict_markers(files_to_check)
    if leftover:
        ocr.rollback_working_tree_code()
        err = f"Marker di conflitto residui in: {', '.join(leftover)}"
        return {"fixed": False, "merged": False, "explanation": err, "manual_steps": build_default_manual_guide(pr, err, parsed["manual_action_steps"]), "used_model": used_model}

    tests_ok, tests_note, changed_files, rolled_back = ocr.verify_and_self_heal_tests(used_model, models, opencode_bin)
    ocr.record_model_outcome(
        state, used_model, ok=True, tests_ok=tests_ok, duration_s=run_dur, error_msg="" if tests_ok else "PR problem fix failed tests"
    )

    if rolled_back or not tests_ok:
        err = f"Test non verdi dopo tentativo di fix su PR #{pr_num}: {parsed.get('problem_explanation_it') or blocker_reason}"
        return {
            "fixed": False,
            "merged": False,
            "explanation": err,
            "manual_steps": build_default_manual_guide(pr, err, parsed["manual_action_steps"]),
            "used_model": used_model,
        }

    if changed_files:
        push_ok, push_msg = ocr.commit_and_push_pr_updates(head_ref, pr_num)
        if not push_ok:
            err = f"Fix applicata in locale ma push su {head_ref} fallito: {push_msg}"
            return {"fixed": False, "merged": False, "explanation": err, "manual_steps": build_default_manual_guide(pr, err, parsed["manual_action_steps"]), "used_model": used_model}

        ocr.post_pr_comment(
            pr_num,
            f"### 🛠️ OpenCode PR Watcher Fix (`{used_model}`)\n"
            f"- **Problema rilevato:** {blocker_reason}\n"
            f"- **Soluzione applicata:** {parsed['summary_it']}\n"
            f"- **File aggiornati:** `{', '.join(changed_files[:10])}`",
        )
        ocr.approve_pull_request(pr_num, parsed.get("summary_it", "Fix applicata automaticamente."))
        merged, merge_msg = ocr.merge_pull_request(pr_num)
        if merged:
            return {"fixed": True, "merged": True, "explanation": parsed["summary_it"], "manual_steps": [], "used_model": used_model}
        err = f"Modifiche pushate sulla PR #{pr_num}, ma merge non ancora completato ({merge_msg})."
        return {
            "fixed": True,
            "merged": False,
            "explanation": err,
            "manual_steps": build_default_manual_guide(pr, err, parsed["manual_action_steps"]),
            "used_model": used_model,
        }

    # Nessuna modifica di codice applicata: riprova il merge o segnala cosa fare manualmente
    merged, merge_msg = ocr.merge_pull_request(pr_num)
    if merged:
        return {"fixed": True, "merged": True, "explanation": parsed["summary_it"] or "PR mergiata.", "manual_steps": [], "used_model": used_model}

    exp = parsed.get("problem_explanation_it") or parsed.get("summary_it") or blocker_reason or f"Merge bloccato ({merge_msg})"
    return {
        "fixed": False,
        "merged": False,
        "explanation": exp,
        "manual_steps": build_default_manual_guide(pr, f"{blocker_reason} | {merge_msg}", parsed["manual_action_steps"]),
        "used_model": used_model,
    }


def _update_branch_if_behind(pr_num: str) -> tuple[bool, str]:
    """Aggiorna il branch della PR se e dietro la base (usa GitHub API)."""
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    repo = (os.environ.get("GITHUB_REPOSITORY") or "").strip()
    if not token or not repo:
        return False, "GITHUB_TOKEN/GITHUB_REPOSITORY mancanti per update-branch"
    try:
        import requests as _req
        url = f"https://api.github.com/repos/{repo}/pulls/{pr_num}/update-branch"
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        r = _req.put(url, headers=headers, timeout=30)
        if r.status_code in (200, 201, 202):
            return True, "branch aggiornato"
        return False, f"update-branch HTTP {r.status_code}: {(r.text or '')[:180]}"
    except Exception as e:
        return False, f"update-branch errore: {e}"


def _refresh_pr_details(pr_num: str) -> dict | None:
    """Rilegge i dettagli di una PR dopo l'update del branch (gh pr view)."""
    refreshed = list_pending_prs(str(pr_num))
    return refreshed[0] if refreshed else None


def process_single_pr(pr: dict, state: dict, opencode_bin: str, avail_models: list[str]) -> dict:
    """Valuta una singola PR aperta: merge se pronta, risolve conflitti se in conflitto, oppure tenta fix/guida."""
    pr_num = str(pr.get("number") or "")
    pr_url = str(pr.get("url") or "")
    mergeable = str(pr.get("mergeable") or "").upper()
    m_state = str(pr.get("mergeStateStatus") or "").upper()

    # 1) Conflitti di merge -> delega a pr_conflict_resolver.py
    if mergeable == "CONFLICTING" or m_state == "DIRTY":
        c_res = pcr.resolve_single_pr_conflict(pr, state, opencode_bin, avail_models, auto_merge=False)
        if c_res.get("resolved"):
            ocr.approve_pull_request(pr_num, str(c_res.get("summary") or "Conflitti risolti automaticamente."))
            merged, m_msg = ocr.merge_pull_request(pr_num)
            return {
                "pr_number": pr_num,
                "url": pr_url,
                "action": "conflict_resolved_and_merged" if merged else "conflict_resolved",
                "merged": merged,
                "model": c_res.get("used_model", ""),
                "detail": c_res.get("summary") or m_msg,
                "manual_steps": [],
            }
        # Se la risoluzione conflitti non ha chiuso il problema, prova diagnosi/guida dettagliata
        err_txt = c_res.get("error") or "Conflitti non risolti automaticamente"
        return {
            "pr_number": pr_num,
            "url": pr_url,
            "action": "needs_manual_action",
            "merged": False,
            "model": c_res.get("used_model", ""),
            "detail": err_txt,
            "manual_steps": build_default_manual_guide(pr, err_txt),
        }

    # 2) Controlla se ci sono check falliti già noti prima di tentare il merge
    ci_pending, ci_failed = ocr._inspect_other_ci_checks(pr)

    def _pending_result(detail: str) -> dict:
        return {
            "pr_number": pr_num,
            "url": pr_url,
            "action": "checks_pending",
            "merged": False,
            "model": "",
            "detail": detail,
            "manual_steps": [],
        }

    # Check CI in corso o stato merge non ancora determinato: non lanciare fix automatiche
    # su una PR che potrebbe diventare pronta da sola al prossimo ciclo.
    if not ci_failed and (ci_pending or m_state == "UNKNOWN"):
        return _pending_result(
            "Check CI in corso o stato merge non ancora determinato: nessuna azione automatica in questa esecuzione."
        )

    if not ci_failed and m_state in ("CLEAN", "HAS_HOOKS", "BEHIND", "UNSPECIFIED", ""):
        # Se il branch e dietro la base, aggiornarlo prima del merge.
        if m_state == "BEHIND":
            upd_ok, upd_msg = _update_branch_if_behind(pr_num)
            if not upd_ok:
                return {
                    "pr_number": pr_num,
                    "url": pr_url,
                    "action": "behind_update_failed",
                    "merged": False,
                    "model": "",
                    "detail": f"Branch dietro la base: update-branch fallito ({upd_msg})",
                    "manual_steps": build_default_manual_guide(pr, f"BEHIND: {upd_msg}"),
                }
            time.sleep(10)
            refreshed = _refresh_pr_details(pr_num)
            if refreshed:
                m_state = str(refreshed.get("mergeStateStatus") or m_state).upper()
                mergeable = str(refreshed.get("mergeable") or mergeable).upper()
                pr = refreshed
            if m_state == "BEHIND":
                return {
                    "pr_number": pr_num,
                    "url": pr_url,
                    "action": "behind_updating",
                    "merged": False,
                    "model": "",
                    "detail": "Branch aggiornato, in attesa che GitHub ricalcoli merge/check.",
                    "manual_steps": [],
                }
        ocr.approve_pull_request(pr_num, "PR pronta: approvazione automatica PR Watcher.")
        merged, m_msg = ocr.merge_pull_request(pr_num)
        if merged:
            return {
                "pr_number": pr_num,
                "url": pr_url,
                "action": "merged",
                "merged": True,
                "model": "",
                "detail": m_msg,
                "manual_steps": [],
            }
        if "CI ancora in corso" in m_msg or "stato merge PR sconosciuto" in m_msg:
            return _pending_result(m_msg)
        blocker = m_msg
    else:
        blocker = f"check CI falliti: {', '.join(ci_failed)}" if ci_failed else f"stato merge={m_state}"

    # 3) Altri problemi -> prova a risolverli con modello free di OpenCode
    fix_res = attempt_opencode_problem_fix(pr, blocker, state, opencode_bin, avail_models)
    if fix_res.get("merged"):
        return {
            "pr_number": pr_num,
            "url": pr_url,
            "action": "fixed_and_merged",
            "merged": True,
            "model": fix_res.get("used_model", ""),
            "detail": fix_res.get("explanation", "Problema risolto e PR mergiata."),
            "manual_steps": [],
        }

    return {
        "pr_number": pr_num,
        "url": pr_url,
        "action": "needs_manual_action",
        "merged": False,
        "model": fix_res.get("used_model", ""),
        "detail": fix_res.get("explanation") or blocker,
        "manual_steps": fix_res.get("manual_steps") or build_default_manual_guide(pr, blocker),
    }


def format_telegram_report(results: list[dict]) -> str:
    """Formatta il report Telegram con esiti e istruzioni dettagliate per eventuali problemi non risolti."""
    header = f"📬 <b>OpenCode PR Watcher — Controllo PR ({len(results)})</b>"
    blocks: list[str] = []
    for r in results:
        pnum = html.escape(str(r.get("pr_number") or "?"))
        act = r.get("action", "")
        mdl = f" <code>({html.escape(str(r['model']))})</code>" if r.get("model") else ""
        detail = html.escape(str(r.get("detail") or "")[:320])
        url = str(r.get("url") or "")
        url_tag = f' • <a href="{html.escape(url, quote=True)}">PR #{pnum}</a>' if url else ""

        lines = []
        if r.get("merged"):
            lines.append(f"🔀 <b>PR #{pnum} mergiata</b>{mdl}{url_tag}\n   {detail}")
        elif act == "conflict_resolved":
            lines.append(f"🔧 <b>PR #{pnum}: conflitti risolti</b>{mdl}{url_tag}\n   {detail}")
        elif act == "checks_pending":
            lines.append(f"⏳ <b>PR #{pnum}: check in corso</b>{mdl}{url_tag}\n   {detail}")
        else:
            lines.append(f"⚠️ <b>PR #{pnum}: intervento richiesto</b>{mdl}{url_tag}\n   <b>Problema:</b> {detail}")
            steps = r.get("manual_steps") or []
            if steps:
                lines.append("   <b>Cosa fare in dettaglio:</b>")
                for idx, stp in enumerate(steps[:6], start=1):
                    lines.append(f"   {idx}. {html.escape(str(stp))}")
        blocks.append("\n".join(lines))

    # tg_send tronca a 3950 caratteri: evita che le ultime PR vadano perse.
    max_chars = 3900
    used = len(header) + 2
    visible: list[str] = []
    omitted = 0
    for block in blocks:
        addition = len(block) + 2
        if used + addition > max_chars:
            omitted += 1
            continue
        visible.append(block)
        used += addition
    if omitted:
        visible.append(f"… e altre {omitted} PR omesse per limite di lunghezza del messaggio.")
    return (header + "\n\n" + "\n\n".join(visible)).strip()


def main():
    state = load_json_safe(ocr.STATE_FILE, {})
    if not isinstance(state, dict):
        state = {}
    initial_state = json.loads(json.dumps(state))

    prs = list_pending_prs(target_pr_number=PR_NUMBER)
    if not prs:
        print("✅ [PR Watcher] Nessuna Pull Request aperta in attesa.")
        if NOTIFY_IF_EMPTY:
            ocr.tg_send("✅ <b>OpenCode PR Watcher:</b> nessuna Pull Request aperta in attesa di merge.")
        return

    opencode_bin = ocr.resolve_opencode_bin()
    avail_models = ocr.discover_available_models(opencode_bin)
    print(f"🔎 [PR Watcher] Trovate {len(prs)} PR aperte | modelli free scoperti={len(avail_models)}")

    results = []
    for pr in prs:
        try:
            res = process_single_pr(pr, state, opencode_bin, avail_models)
        except Exception as exc:
            # Un errore imprevisto su una PR non deve bloccare l'elaborazione delle altre.
            try:
                pcr._abort_merge_safely()
            except Exception:
                ocr.rollback_working_tree_code()
            detail = f"Eccezione imprevista durante l'elaborazione: {str(exc)[:200]}"
            res = {
                "pr_number": str(pr.get("number") or "?"),
                "url": str(pr.get("url") or ""),
                "action": "needs_manual_action",
                "merged": False,
                "model": "",
                "detail": detail,
                "manual_steps": build_default_manual_guide(pr, detail),
            }
        results.append(res)

    ocr._run_cmd(["git", "fetch", "origin", "main"], timeout=45)
    ocr._run_cmd(["git", "checkout", "main"], timeout=30)
    ocr._run_cmd(["git", "pull", "--ff-only", "origin", "main"], timeout=45)
    remote_state = load_json_safe(ocr.STATE_FILE, {})
    state["last_pr_watch_at"] = datetime.now(timezone.utc).isoformat()
    merged_state = merge_opencode_state(initial_state, remote_state, state)
    atomic_write_json(ocr.STATE_FILE, merged_state)

    ocr.tg_send(format_telegram_report(results))


if __name__ == "__main__":
    main()
