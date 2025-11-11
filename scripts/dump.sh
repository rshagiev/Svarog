#!/usr/bin/env bash
set -euo pipefail

OUT_FILE="SVAROK_DUMP.txt"

if command -v git >/dev/null 2>&1; then
  GIT_HEAD=$(git rev-parse --short HEAD 2>/dev/null || echo "untracked")
  GIT_STATUS=$(git status -sb 2>/dev/null || echo "no-status")
else
  GIT_HEAD="no-git"
  GIT_STATUS="git-not-found"
fi

{
  echo "===META==="
  echo "generated_at=$(date -u +"%Y-%m-%dT%H:%M:%SZ")"
  echo "git_head=${GIT_HEAD}"
  echo "stage=${STAGE:-local}"
  echo "===TREE==="
  if command -v git >/dev/null 2>&1 && git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    git ls-tree -r --name-only HEAD
  else
    find . -maxdepth 5 -type f | sort
  fi
  echo "===FILES==="
  if command -v git >/dev/null 2>&1 && git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    printf '%s\n' "$GIT_STATUS"
  else
    echo "git-status=unavailable"
  fi
} > "${OUT_FILE}"

echo "Dump saved to ${OUT_FILE}"
