#!/usr/bin/env bash
set -u

COMMIT_MSG="${1:-Automated update [skip ci]}"
BRANCH="${2:-$(git rev-parse --abbrev-ref HEAD)}"
# Su HEAD detached (es. checkout di un commit) manteniamo il vecchio comportamento su main
if [ -z "$BRANCH" ] || [ "$BRANCH" = "HEAD" ]; then
  BRANCH="main"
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
      for cfile in $(git diff --name-only --diff-filter=U 2>/dev/null || true); do
        case "$cfile" in
          drive_social_history.json|drive_social_proposals.json|translation_quality_history.json|ai_quality_history.json|history.json)
            TMP_OURS=$(mktemp)
            TMP_THEIRS=$(mktemp)
            git show ":2:$cfile" > "$TMP_OURS" 2>/dev/null || echo "{}" > "$TMP_OURS"
            git show ":3:$cfile" > "$TMP_THEIRS" 2>/dev/null || echo "{}" > "$TMP_THEIRS"
            if [ "$cfile" = "drive_social_history.json" ]; then
              python3 -c '
import json, sys
from pathlib import Path
from scripts.merge_state_json import merge_drive_social_history
r = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
l = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
Path(sys.argv[3]).write_text(json.dumps(merge_drive_social_history(r, l), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
' "$TMP_OURS" "$TMP_THEIRS" "$cfile"
            elif [ "$cfile" = "drive_social_proposals.json" ]; then
              python3 -c '
import json, sys
from pathlib import Path
from scripts.merge_state_json import merge_drive_social_proposals
r = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
l = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
Path(sys.argv[3]).write_text(json.dumps(merge_drive_social_proposals(r, l), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
' "$TMP_OURS" "$TMP_THEIRS" "$cfile"
            fi
            rm -f "$TMP_OURS" "$TMP_THEIRS"
            git add "$cfile"
            ;;
        esac
      done
      if ! git diff --name-only --diff-filter=U 2>/dev/null | grep -q .; then
        GIT_EDITOR=true git rebase --continue 2>/dev/null || true
      fi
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
