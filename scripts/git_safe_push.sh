#!/usr/bin/env bash
set -u

COMMIT_MSG="${1:-Automated update [skip ci]}"
BRANCH="${2:-$(git rev-parse --abbrev-ref HEAD)}"
# Su HEAD detached (es. checkout di un commit) manteniamo il vecchio comportamento su main
if [ -z "$BRANCH" ] || [ "$BRANCH" = "HEAD" ]; then
  BRANCH="main"
fi

# Se GIT_PUSH_TOKEN è impostato (es. token del bot con bypass sul ruleset di main),
# usa quel token per push/fetch su origin al posto del GITHUB_TOKEN del checkout.
# Il token non finisce nell'URL di origin: resta in un header git locale,
# rimosso all'uscita dallo script.
EXTRAHEADER_SET=0
PREV_EXTRAHEADER="$(git config --local --get "http.https://github.com/.extraheader" 2>/dev/null || true)"
HAD_PREV_EXTRAHEADER=0
[ -n "$PREV_EXTRAHEADER" ] && HAD_PREV_EXTRAHEADER=1
cleanup_push_auth() {
  if [ "$EXTRAHEADER_SET" = "1" ]; then
    if [ "$HAD_PREV_EXTRAHEADER" = "1" ]; then
      git config --local "http.https://github.com/.extraheader" "$PREV_EXTRAHEADER" >/dev/null 2>&1 || true
    else
      git config --local --unset-all "http.https://github.com/.extraheader" >/dev/null 2>&1 || true
    fi
  fi
}
trap cleanup_push_auth EXIT
if [ -n "${GIT_PUSH_TOKEN:-}" ]; then
  git config --local --unset-all "http.https://github.com/.extraheader" >/dev/null 2>&1 || true
  AUTH_B64="$(printf 'x-access-token:%s' "$GIT_PUSH_TOKEN" | base64 | tr -d '\n')"
  git config --local "http.https://github.com/.extraheader" "AUTHORIZATION: basic ${AUTH_B64}"
  EXTRAHEADER_SET=1
fi

MAX_ATTEMPTS="${GIT_SAFE_PUSH_RETRIES:-6}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Stato runtime: con STATE_REPO va nel repository privato, mai in questo repository.
# Su un repository pubblico (STATE_ONLY_PRIVATE=1) non viene comunque committato.
if [ -n "${STATE_REPO:-}" ] || [ "${STATE_ONLY_PRIVATE:-0}" = "1" ]; then
  STATE_STAGED=()
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    if PYTHONPATH="${SCRIPT_DIR}/.." python3 -c 'import sys, state_paths; sys.exit(0 if state_paths.is_state_file(sys.argv[1]) else 1)' "$f"; then
      STATE_STAGED+=("$f")
    fi
  done < <(git diff --staged --name-only)
  if [ "${#STATE_STAGED[@]}" -gt 0 ]; then
    if [ -n "${STATE_REPO:-}" ]; then
      python3 "${SCRIPT_DIR}/state_repo.py" push "${STATE_STAGED[@]}" || exit 1
    else
      echo "⚠️ STATE_REPO non configurato: stato NON salvato (repository pubblico)."
    fi
    git reset -q HEAD -- "${STATE_STAGED[@]}"
  fi
fi

# 1) Committa eventuali modifiche già in staging
if ! git diff --staged --quiet; then
  git commit -m "$COMMIT_MSG" || {
    echo "❌ git commit fallito in git_safe_push.sh"
    exit 1
  }
fi

# Se non ci sono commit ahead rispetto a origin/$BRANCH, esci pulito
git fetch origin "$BRANCH" >/dev/null 2>&1 || true
AHEAD_COUNT="$(git rev-list --count "origin/${BRANCH}..HEAD" 2>/dev/null || echo 1)"
if [ "$AHEAD_COUNT" = "0" ]; then
  echo "ℹ️ Nessuna nuova commit da pushare su ${BRANCH}."
  exit 0
fi

resolve_rebase_conflicts_if_state_only() {
  # Chiamata solo dopo un rebase fallito: se non c'è un rebase in corso il fallimento
  # non dipende da conflitti risolvibili, quindi va segnalato come errore.
  if [ ! -d ".git/rebase-merge" ] && [ ! -d ".git/rebase-apply" ]; then
    return 1
  fi

  local max_steps=10
  local step=0
  while [ -d ".git/rebase-merge" ] || [ -d ".git/rebase-apply" ]; do
    step=$((step + 1))
    if [ "$step" -gt "$max_steps" ]; then
      git rebase --abort >/dev/null 2>&1 || true
      return 1
    fi

    local conflicted
    conflicted="$(git diff --name-only --diff-filter=U)"
    if [ -z "$conflicted" ]; then
      GIT_EDITOR=true git rebase --continue >/dev/null 2>&1 && continue
      git rebase --abort >/dev/null 2>&1 || true
      return 1
    fi

    local f
    for f in $conflicted; do
      if ! python3 "${SCRIPT_DIR}/merge_state_json.py" "$f"; then
        git rebase --abort >/dev/null 2>&1 || true
        return 1
      fi
      git add "$f"
    done

    if GIT_EDITOR=true git rebase --continue; then
      return 0
    fi
  done
  return 0
}

attempt=1
while [ "$attempt" -le "$MAX_ATTEMPTS" ]; do
  # Assicura stato pulito prima di ogni tentativo di rebase
  if [ -d ".git/rebase-merge" ] || [ -d ".git/rebase-apply" ]; then
    git rebase --abort >/dev/null 2>&1 || true
  fi

  git fetch origin "$BRANCH" || true

  rebase_ok=0
  if git rebase --autostash "origin/${BRANCH}"; then
    rebase_ok=1
  else
    if resolve_rebase_conflicts_if_state_only; then
      rebase_ok=1
    fi
  fi

  if [ "$rebase_ok" -eq 1 ]; then
    if git push origin "$BRANCH"; then
      echo "✅ Push completato su ${BRANCH} (tentativo ${attempt}/${MAX_ATTEMPTS})."
      exit 0
    fi
  fi

  if [ "$attempt" -lt "$MAX_ATTEMPTS" ]; then
    sleep_s=$((attempt * 3))
    [ "$sleep_s" -gt 12 ] && sleep_s=12
    echo "⚠️ Push/rebase tentativo ${attempt}/${MAX_ATTEMPTS} non riuscito, riprovo tra ${sleep_s}s..."
    sleep "$sleep_s"
  fi
  attempt=$((attempt + 1))
done

echo "❌ git_safe_push.sh fallito dopo ${MAX_ATTEMPTS} tentativi."
exit 1
