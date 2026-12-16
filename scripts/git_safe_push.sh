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
if [ -n "${GIT_PUSH_TOKEN:-}" ]; then
  git config --local --unset-all "http.https://github.com/.extraheader" >/dev/null 2>&1 || true
  git remote set-url origin "https://x-access-token:${GIT_PUSH_TOKEN}@github.com/${GITHUB_REPOSITORY:-imerioSp/MusicCreation}.git"
fi

MAX_ATTEMPTS="${GIT_SAFE_PUSH_RETRIES:-6}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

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
