#!/usr/bin/env bash
set -euo pipefail

COMMIT_MSG="${1:-Automated state update}"
MAX_RETRIES="${2:-6}"

if git diff --staged --quiet; then
  echo "ℹ️ Nessuna modifica in stage da committare."
  exit 0
fi

git commit -m "$COMMIT_MSG"

for attempt in $(seq 1 "$MAX_RETRIES"); do
  git fetch origin main
  if git rebase --autostash origin/main; then
    if git push origin HEAD:main; then
      echo "✅ Push completato al tentativo ${attempt}/${MAX_RETRIES}."
      exit 0
    fi
  else
    git rebase --abort 2>/dev/null || true
  fi

  wait_s=$((attempt * 2 + (RANDOM % 3)))
  echo "⚠️ Push/rebase tentativo ${attempt}/${MAX_RETRIES} non riuscito, riprovo tra ${wait_s}s..."
  sleep "$wait_s"
done

echo "❌ git_safe_push.sh fallito dopo ${MAX_RETRIES} tentativi."
exit 1
