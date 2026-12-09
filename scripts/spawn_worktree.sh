#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "Uso: $0 <nombre-feature>"
  echo "Ejemplo: $0 sqlite-portfolio-ledger"
  exit 1
fi

FEATURE_SLUG="$1"
BRANCH="feature/${FEATURE_SLUG#feature/}"
WORKTREE_DIR=".worktrees/${FEATURE_SLUG#feature/}"

BASE_BRANCH="develop"
if ! git show-ref --verify --quiet "refs/heads/${BASE_BRANCH}"; then
  BASE_BRANCH="main"
fi

mkdir -p .worktrees

if git show-ref --verify --quiet "refs/heads/${BRANCH}"; then
  echo "La rama ${BRANCH} ya existe. Creando worktree en ${WORKTREE_DIR}..."
  git worktree add "${WORKTREE_DIR}" "${BRANCH}"
else
  echo "Creando rama ${BRANCH} desde ${BASE_BRANCH} en ${WORKTREE_DIR}..."
  git worktree add -b "${BRANCH}" "${WORKTREE_DIR}" "${BASE_BRANCH}"
fi

echo ""
echo "Worktree listo para un agente pequeño:"
echo "  Ruta:  ${WORKTREE_DIR}"
echo "  Rama:  ${BRANCH}"
echo "  Base:  ${BASE_BRANCH}"
echo ""
echo "Cuando el agente termine:"
echo "  1. cd ${WORKTREE_DIR} && uv run pytest -v"
echo "  2. git checkout develop && git merge --no-ff ${BRANCH}"
echo "  3. git worktree remove ${WORKTREE_DIR}"
