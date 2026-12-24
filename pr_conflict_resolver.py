"""Risoluzione automatica dei conflitti sulle pull request."""

import html
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import opencode_reviewer as ocr
from core_utils import atomic_write_json, load_json_safe
from scripts.merge_state_json import merge_opencode_state


def _env_int(name: str, default: int) -> int:
    """Legge un intero da env con fallback sicuro su valore non numerico."""
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _prompt_literal(value: object, max_chars: int = 200) -> str:
    """Normalizza testo non attendibile evitando che newline/istruzioni injectino il prompt."""
    flat = re.sub(r"[\r\n\t]+", " ", str(value or "")).strip()
    return flat[:max_chars]


PR_NUMBER = os.environ.get("PR_NUMBER", "").strip()
NOTIFY_IF_EMPTY = os.environ.get("NOTIFY_IF_EMPTY", "0").strip().lower() in ("1", "true", "yes")
AUTO_MERGE_AFTER_RESOLVE = os.environ.get("AUTO_MERGE_AFTER_RESOLVE", "0").strip().lower() not in ("0", "false", "no")
MAX_PRS_PER_RUN = max(1, _env_int("MAX_CONFLICT_PRS_PER_RUN", 5))

# Riconosce i marker git non ambigui (inizio/fine conflitto e base diff3).
# La linea di soli "=======" è volutamente esclusa: è identica all'underline
# setext del Markdown e genererebbe falsi positivi su README/documentazione.
_CONFLICT_MARKER_RE = re.compile(r"^(?:<{7}|>{7}|\|{7})(?:\s|$)", re.MULTILINE)


def list_conflicting_prs(target_pr_number: str = "") -> list[dict]:
    """
    Individua le Pull Request aperte con conflitti di merge (CONFLICTING / DIRTY).
    Se GitHub restituisce mergeable=UNKNOWN, richiama `gh pr view` per forzare il calcolo.
    """
    fields = "number,state,title,headRefName,baseRefName,mergeable,mergeStateStatus,url,isDraft,isCrossRepository"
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
        proc = ocr._run_cmd(["gh", "pr", "list", "--state", "open", "--limit", "25", "--json", fields], timeout=30)
        if proc.returncode != 0:
            return []
        try:
            prs = json.loads(proc.stdout or "[]")
            if not isinstance(prs, list):
                prs = []
        except Exception:
            return []

    conflicting: list[dict] = []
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
            v_proc = ocr._run_cmd(["gh", "pr", "view", num, "--json", "mergeable,mergeStateStatus"], timeout=25)
            if v_proc.returncode == 0:
                try:
                    v_data = json.loads(v_proc.stdout or "{}")
                    mergeable = str(v_data.get("mergeable") or mergeable).upper()
                    m_state = str(v_data.get("mergeStateStatus") or m_state).upper()
                except Exception:
                    pass

        if mergeable == "CONFLICTING" or m_state == "DIRTY":
            pr["mergeable"] = mergeable
            pr["mergeStateStatus"] = m_state
            conflicting.append(pr)

    return conflicting[:MAX_PRS_PER_RUN]


def select_conflict_models_runtime(
    available_models: list[str] | None,
    *,
    pr_number: str,
    conflicted_files: list[str],
    state: dict | None = None,
    openrouter_meta: dict[str, dict] | None = None,
    use_llm_router: bool = True,
) -> tuple[list[str], str]:
    """
    Sceglie automaticamente a runtime il miglior modello gratuito di OpenCode/OpenRouter
    ottimizzato per la risoluzione di conflitti git (alta precisione su codice, ragionamento e 1M/200K context).
    """
    files_preview = ", ".join(conflicted_files[:8])
    ctx_summary = (
        f"Risoluzione conflitti git merge PR #{pr_number} su {len(conflicted_files)} file ({files_preview}). "
        "Priorità assoluta: precisione sintattica Python/YAML, preservazione logica di entrambi i branch, zero marker residui."
    )
    models, reason = ocr.select_best_models_runtime(
        available_models,
        effective_mode="pr",
        context_chars=max(8000, len(conflicted_files) * 4000),
        context_summary=ctx_summary,
        state=state,
        openrouter_meta=openrouter_meta,
        use_llm_router=use_llm_router,
    )

    # Se non c'è override manuale, applica un micro-riordino che privilegia modelli coder/reasoning/deepseek/glm
    if not os.environ.get("OPENCODE_MODEL", "").strip() and len(models) > 1:
        def _conflict_affinity(mid: str) -> int:
            low = mid.lower()
            if any(k in low for k in ("deepseek-v4", "qwen3-coder", "deepseek-r1", "glm-5", "codestral", "devstral")):
                return 0
            if any(k in low for k in ("coder", "code", "deepseek", "glm", "big-pickle")):
                return 1
            return 2

        def _prov_rank(mid: str) -> int:
            low = mid.lower()
            if low.startswith("meta/"):
                return 0
            if low.startswith("opencode/"):
                return 1
            return 2

        models = sorted(models, key=lambda m: (_prov_rank(m), _conflict_affinity(m), models.index(m)))

    return models, reason or "selezione dinamica conflitti"


def build_conflict_resolution_prompt(pr: dict, conflicted_files: list[str]) -> str:
    """Costruisce un prompt chirurgico per risolvere i conflitti di merge preservando entrambe le modifiche."""
    pr_num = _prompt_literal(pr.get("number", "?"), 20)
    pr_title = _prompt_literal(pr.get("title", ""), 200)
    head_ref = _prompt_literal(pr.get("headRefName", ""), 100)
    base_ref = _prompt_literal(pr.get("baseRefName", "main"), 100)
    files_list = "\n".join(f"- {_prompt_literal(f, 200)}" for f in conflicted_files[:50])

    return (
        f"Sei un Senior Staff Python & DevOps Engineer. Devi risolvere i conflitti di git merge della Pull Request #{pr_num} "
        f"(`{head_ref}` ← `origin/{base_ref}`).\n"
        f"Titolo PR: {pr_title}\n\n"
        f"FILE CON CONFLITTI ATTIVI (contenenti marker <<<<<<< / ======= / >>>>>>>):\n"
        f"{files_list}\n\n"
        "REGOLE OBBLIGATORIE:\n"
        "1. Apri ogni file elencato sopra e risolvi TUTTI i conflitti combinando correttamente le modifiche utili di entrambi i branch "
        "(non scartare ciecamente né `main` né il lavoro della PR).\n"
        "2. Assicurati che NON resti alcun marker di conflitto (`<<<<<<<`, `=======`, `>>>>>>>`) in nessun file.\n"
        "3. Se i conflitti riguardano JSON di stato o YAML di workflow, garantisci sintassi 100% valida.\n"
        "4. Esegui `TESTING=1 OPENCODE_LLM_ROUTER=0 python3 -m unittest discover -s tests` e assicurati che TUTTI i test passino.\n"
        "5. NON eseguire mai `git commit`, `git push`, `git merge --abort` o `gh pr`: ci pensa l'orchestratore.\n"
        f"6. Al termine scrivi `{ocr.REPORT_FILE}` con JSON valido: "
        '{"summary_it": "Sintesi chiara in italiano di come hai risolto i conflitti", '
        '"applied_fixes": ["file: scelta di merge applicata"], "tests_reviewed": "esito test", "decision_proposals": []}.'
    )


def find_remaining_conflict_markers(file_paths: list[str]) -> list[str]:
    """Ritorna i file che contengono ancora marker di conflitto git non risolti."""
    bad: list[str] = []
    for fp in file_paths or []:
        p = Path(fp)
        if not p.is_file():
            continue
        try:
            content = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if _CONFLICT_MARKER_RE.search(content):
            bad.append(fp)
    return bad


def verify_python_syntax(file_paths: list[str]) -> tuple[bool, str]:
    """Verifica la compilazione sintattica di tutti i file .py coinvolti.

    Usa ``compile()`` sulla sorgente per non lasciare artefatti ``.pyc`` nel
    working tree (che verrebbero poi inclusi da ``git add -A``).
    """
    for fp in file_paths or []:
        p = Path(fp)
        if not str(fp).endswith(".py") or not p.is_file():
            continue
        try:
            compile(p.read_bytes(), fp, "exec")
        except SyntaxError as exc:
            return False, f"SyntaxError in {fp}: {exc}"
        except (OSError, ValueError) as exc:
            return False, f"Impossibile compilare {fp}: {exc}"
    return True, "ok"


def _abort_merge_safely() -> None:
    ocr._run_cmd(["git", "merge", "--abort"], timeout=30)
    # Ripristina i file tracciati e rimuove eventuali artefatti creati da OpenCode
    # (nuovi file non tracciati), evitando contaminazioni tra PR successive.
    ocr.rollback_working_tree_code()
    ocr._cleanup_report_file()


def _discard_runtime_state_changes(conflicted_files: list[str]) -> None:
    """Impedisce che file di stato runtime finiscano nel commit di risoluzione.

    I file protetti che erano essi stessi in conflitto vengono lasciati intatti:
    in quel caso la risoluzione fa parte del codice della PR.
    """
    protected = sorted(f for f in ocr.PROTECTED_STATE_FILES if f not in set(conflicted_files))
    if protected:
        ocr._run_cmd(["git", "checkout", "--", *protected], timeout=30)


def resolve_single_pr_conflict(
    pr: dict,
    state: dict,
    opencode_bin: str,
    avail_models: list[str],
    *,
    auto_merge: bool | None = None,
) -> dict:
    """Esegue fetch, merge con base, risoluzione conflitti via OpenCode, gate test e push sul branch PR."""
    pr_num = str(pr.get("number") or "")
    head_ref = str(pr.get("headRefName") or "")
    base_ref = str(pr.get("baseRefName") or "main")
    pr_url = str(pr.get("url") or "")
    if not pr_num.isdigit() or not head_ref or not base_ref:
        return {"pr_number": pr_num, "resolved": False, "error": "PR senza numero/branch validi"}

    print(f"🔧 [Conflict Resolver] Analisi PR #{pr_num} ({head_ref} <- {base_ref})...")

    f_proc = ocr._run_cmd(["git", "fetch", "origin", base_ref, head_ref], timeout=60)
    if f_proc.returncode != 0:
        return {"pr_number": pr_num, "resolved": False, "error": f"git fetch fallito: {(f_proc.stderr or f_proc.stdout).strip()[:200]}"}

    co_proc = ocr._run_cmd(["git", "checkout", "-B", head_ref, f"origin/{head_ref}"], timeout=30)
    if co_proc.returncode != 0:
        return {"pr_number": pr_num, "resolved": False, "error": f"git checkout fallito: {(co_proc.stderr or co_proc.stdout).strip()[:200]}"}

    ocr._ensure_git_identity()
    merge_proc = ocr._run_cmd(["git", "merge", "--no-edit", f"origin/{base_ref}"], timeout=60)
    if merge_proc.returncode == 0:
        # Merge pulito senza conflitti reali: aggiorna comunque il branch PR se ci sono commit di merge
        push_p = ocr._run_cmd(["git", "push", "origin", head_ref], timeout=60)
        do_merge = AUTO_MERGE_AFTER_RESOLVE if auto_merge is None else bool(auto_merge)
        merged, merge_msg = False, ""
        if push_p.returncode == 0 and do_merge and pr_num:
            ocr.approve_pull_request(pr_num, "Branch riallineato senza conflitti: approvazione automatica.")
            merged, merge_msg = ocr.merge_pull_request(pr_num)
        return {
            "pr_number": pr_num,
            "head_ref": head_ref,
            "url": pr_url,
            "resolved": push_p.returncode == 0,
            "merged": merged,
            "merge_msg": merge_msg,
            "used_model": "git-auto-merge",
            "conflicted_files": [],
            "summary": "Branch riallineato pulitamente senza conflitti residui.",
            "error": "" if push_p.returncode == 0 else (push_p.stderr or push_p.stdout).strip()[:200],
        }

    unmerged_raw = ocr._git_output(["diff", "--name-only", "--diff-filter=U"])
    conflicted_files = [ln.strip() for ln in unmerged_raw.splitlines() if ln.strip()]
    if not conflicted_files:
        _abort_merge_safely()
        return {"pr_number": pr_num, "resolved": False, "error": f"git merge fallito senza file unmerged: {(merge_proc.stderr or merge_proc.stdout).strip()[:200]}"}

    models, reason = select_conflict_models_runtime(
        avail_models,
        pr_number=pr_num,
        conflicted_files=conflicted_files,
        state=state,
    )
    print(f"🧠 [Conflict Resolver PR #{pr_num}] Modelli free ({reason}): {', '.join(models[:6])}")

    prompt = build_conflict_resolution_prompt(pr, conflicted_files)
    ok_run, used_model, stdout_txt, run_dur = ocr.run_opencode_with_fallback(prompt, models, opencode_bin, state=state, effective_mode="conflict_resolution")
    if not ok_run:
        _abort_merge_safely()
        return {"pr_number": pr_num, "resolved": False, "error": f"OpenCode fallito: {stdout_txt[:260]}"}

    report = ocr.parse_review_report(stdout_txt)
    ocr._cleanup_report_file()

    # Safety Gate 1: nessun marker residuo
    leftover = find_remaining_conflict_markers(conflicted_files)
    if leftover:
        _abort_merge_safely()
        ocr.record_model_outcome(state, used_model, ok=True, tests_ok=False, duration_s=run_dur, error_msg=f"conflict markers in {leftover}")
        return {"pr_number": pr_num, "resolved": False, "used_model": used_model, "error": f"Marker di conflitto ancora presenti in: {', '.join(leftover)}"}

    # Safety Gate 2: sintassi Python valida
    syn_ok, syn_err = verify_python_syntax(conflicted_files)
    if not syn_ok:
        _abort_merge_safely()
        ocr.record_model_outcome(state, used_model, ok=True, tests_ok=False, duration_s=run_dur, error_msg=syn_err)
        return {"pr_number": pr_num, "resolved": False, "used_model": used_model, "error": syn_err}

    # Safety Gate 3: suite unit test verde (zero token AI) con 1 pass di auto-riparazione
    tests_ok, test_out = ocr.run_unit_tests_gate()
    if not tests_ok:
        print(f"⚠️ [Conflict Resolver PR #{pr_num}] Test falliti dopo merge, avvio 1 pass di self-heal...")
        heal_prompt = (
            f"Dopo la risoluzione dei conflitti nella PR #{pr_num} alcuni test unitari falliscono. "
            "Correggi i file risolti (senza lasciare marker di conflitto e senza fare git commit/push) "
            "finché `TESTING=1 OPENCODE_LLM_ROUTER=0 python3 -m unittest discover -s tests` passa al 100%.\n\n"
            f"ERRORE TEST:\n```\n{test_out}\n```"
        )
        heal_ok, _, heal_out, _ = ocr.run_opencode_with_fallback(
            heal_prompt,
            [used_model] + [m for m in models if m != used_model][:2],
            opencode_bin,
            state=state,
        )
        ocr._cleanup_report_file()
        if not heal_ok:
            tests_ok, test_out = False, f"Self-heal OpenCode fallito: {heal_out[-220:]}"
        elif find_remaining_conflict_markers(conflicted_files):
            tests_ok = False
        else:
            tests_ok, test_out = ocr.run_unit_tests_gate()

    if not tests_ok:
        _abort_merge_safely()
        ocr.record_model_outcome(state, used_model, ok=True, tests_ok=False, duration_s=run_dur, error_msg="unit tests failed after conflict resolution")
        return {"pr_number": pr_num, "resolved": False, "used_model": used_model, "error": f"Test falliti dopo risoluzione conflitti: {test_out[-220:]}"}

    ocr.record_model_outcome(state, used_model, ok=True, tests_ok=True, duration_s=run_dur)

    # Stage, commit di merge e push sul branch della PR
    _discard_runtime_state_changes(conflicted_files)
    ocr._run_cmd(["git", "add", "-A"], timeout=30)
    c_proc = ocr._run_cmd(
        ["git", "commit", "-m", f"Resolve merge conflicts with {base_ref} via OpenCode [opencode-conflict-fix]"],
        timeout=30,
    )
    if c_proc.returncode != 0:
        _abort_merge_safely()
        return {"pr_number": pr_num, "resolved": False, "used_model": used_model, "error": f"git commit fallito: {(c_proc.stderr or c_proc.stdout).strip()[:200]}"}

    p_proc = ocr._run_cmd(["git", "push", "origin", head_ref], timeout=60)
    if p_proc.returncode != 0:
        return {"pr_number": pr_num, "resolved": False, "used_model": used_model, "error": f"git push fallito: {(p_proc.stderr or p_proc.stdout).strip()[:200]}"}

    comment_lines = [
        f"### 🔧 OpenCode Conflict Resolver (`{used_model}`)",
        f"- **Conflitti risolti con `{base_ref}`:** `{', '.join(conflicted_files[:12])}`",
        "- **Suite unit test:** ✅ Verde (0 token AI)",
        f"- **Riepilogo:** {report['summary_it']}",
    ]
    if report.get("applied_fixes"):
        comment_lines.append("- **Dettaglio scelte di merge:**\n" + "\n".join(f"  - {fx}" for fx in report["applied_fixes"][:8]))
    ocr.post_pr_comment(pr_num, "\n".join(comment_lines))

    do_merge = AUTO_MERGE_AFTER_RESOLVE if auto_merge is None else bool(auto_merge)
    merged = False
    merge_msg = ""
    if do_merge and pr_num:
        ocr.approve_pull_request(pr_num, report.get("summary_it", "Conflitti risolti automaticamente."))
        merged, merge_msg = ocr.merge_pull_request(pr_num)

    return {
        "pr_number": pr_num,
        "head_ref": head_ref,
        "url": pr_url,
        "resolved": True,
        "merged": merged,
        "merge_msg": merge_msg,
        "used_model": used_model,
        "selection_reason": reason,
        "conflicted_files": conflicted_files,
        "summary": report["summary_it"],
        "duration_s": run_dur,
    }


def main():
    state = load_json_safe(ocr.STATE_FILE, {})
    if not isinstance(state, dict):
        state = {}
    initial_state = json.loads(json.dumps(state))

    conflicting_prs = list_conflicting_prs(target_pr_number=PR_NUMBER)
    if not conflicting_prs:
        print("✅ [Conflict Resolver] Nessuna Pull Request aperta con conflitti.")
        if NOTIFY_IF_EMPTY:
            ocr.tg_send("✅ <b>OpenCode Conflict Resolver:</b> nessuna Pull Request aperta con conflitti.")
        return

    opencode_bin = ocr.resolve_opencode_bin()
    avail_models = ocr.discover_available_models(opencode_bin)
    print(f"🔎 [Conflict Resolver] Trovate {len(conflicting_prs)} PR con conflitti | modelli scoperti={len(avail_models)}")

    results = []
    for pr in conflicting_prs:
        try:
            res = resolve_single_pr_conflict(pr, state, opencode_bin, avail_models)
        except Exception as exc:
            # Un errore imprevisto su una singola PR non deve bloccare le altre.
            try:
                _abort_merge_safely()
            except Exception:
                pass
            res = {
                "pr_number": str(pr.get("number") or "?"),
                "resolved": False,
                "error": f"Eccezione imprevista: {str(exc)[:200]}",
            }
        results.append(res)

    # Torna su main per salvare lo storico performance dei modelli senza sporcare i branch PR
    ocr._run_cmd(["git", "fetch", "origin", "main"], timeout=45)
    ocr._run_cmd(["git", "checkout", "main"], timeout=30)
    ocr._run_cmd(["git", "pull", "--ff-only", "origin", "main"], timeout=45)
    remote_state = load_json_safe(ocr.STATE_FILE, {})
    state["last_conflict_check_at"] = datetime.now(timezone.utc).isoformat()
    merged_state = merge_opencode_state(initial_state, remote_state, state)
    atomic_write_json(ocr.STATE_FILE, merged_state)

    lines = [f"🔧 <b>OpenCode — Risoluzione Conflitti PR ({len(results)})</b>\n"]
    for r in results:
        pnum = html.escape(str(r.get("pr_number") or "?"))
        mdl = html.escape(str(r.get("used_model") or "n/d"))
        if r.get("resolved"):
            files_str = ", ".join(r.get("conflicted_files") or []) or "riallineamento"
            merge_tag = " • 🔀 mergiata" if r.get("merged") else ""
            lines.append(
                f"✅ <b>PR #{pnum}</b> (<code>{mdl}</code>{merge_tag})\n"
                f"   📁 <code>{html.escape(files_str[:120])}</code>\n"
                f"   📝 {html.escape(str(r.get('summary') or '')[:220])}"
            )
        else:
            lines.append(
                f"❌ <b>PR #{pnum}</b> (<code>{mdl}</code>): {html.escape(str(r.get('error') or 'errore sconosciuto')[:220])}"
            )
    ocr.tg_send("\n".join(lines))


if __name__ == "__main__":
    main()
