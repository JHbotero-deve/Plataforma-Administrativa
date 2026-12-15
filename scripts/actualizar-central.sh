#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
REPO_DIR="${HOME}/Plataforma-Administrativa"
BRANCH="main"
cd "${REPO_DIR}"

case "${1:-update}" in
  setup|update|pull)
    git fetch origin
    git checkout "${BRANCH}"
    git pull --ff-only origin "${BRANCH}"
    echo "OK: actualizado"
    git log --oneline -5
    ;;
  status)
    git status -sb
    git log --oneline -5
    ;;
  push)
    git push -u origin "${BRANCH}"
    ;;
  commit)
    shift
    git add -A
    git commit -m "$*"
    git log --oneline -3
    ;;
  *)
    echo "Uso: $0 setup|update|status|push|commit \"mensaje\""
    ;;
esac
