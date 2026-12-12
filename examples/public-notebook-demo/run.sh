#!/usr/bin/env bash
set -euo pipefail

DEMO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NOTEBOOK="${DEMO_DIR}/notebook"

if [[ -n "${FLIP_BIN:-}" ]]; then
  # shellcheck disable=SC2206
  FLIP_CMD=(${FLIP_BIN})
elif command -v flip >/dev/null 2>&1; then
  FLIP_CMD=(flip)
elif command -v uv >/dev/null 2>&1; then
  FLIP_CMD=(uv run --project "${DEMO_DIR}/../.." flip)
else
  echo "error: install flip (uv tool install --python 3.12 flip-notebook) or set FLIP_BIN" >&2
  exit 1
fi

echo "==> 1. Structural & custody audit (flip doctor)"
"${FLIP_CMD[@]}" --notebook "${NOTEBOOK}" doctor

echo ""
echo "==> 2. Notebook hot view (flip show)"
"${FLIP_CMD[@]}" --notebook "${NOTEBOOK}" show

echo ""
echo "==> 3. Claims grouped by verification status (flip show --claims)"
"${FLIP_CMD[@]}" --notebook "${NOTEBOOK}" show --claims

echo ""
echo "==> 4. Claim -> evidence proof: inspect verified claim C1 (flip resolve C1)"
"${FLIP_CMD[@]}" --notebook "${NOTEBOOK}" resolve C1

echo ""
echo "==> 5. Backing source & grade rationale: inspect grade-A source F1 (flip resolve F1 + grade --explain)"
"${FLIP_CMD[@]}" --notebook "${NOTEBOOK}" resolve F1
"${FLIP_CMD[@]}" --notebook "${NOTEBOOK}" grade F1 --explain

echo ""
echo "==> 6. Question journey (flip question list)"
"${FLIP_CMD[@]}" --notebook "${NOTEBOOK}" question list
