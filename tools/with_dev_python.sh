#!/usr/bin/env bash
# Run a command with the repo .venv Python 3.12+ (creates venv if missing).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if [[ ! -x .venv/bin/python ]]; then
  bash tools/bootstrap_dev_env.sh
fi
# Prefer venv python over PATH python3 (often 3.9 on macOS)
export PATH="$ROOT/.venv/bin:$PATH"
export PYTHONPATH="${PYTHONPATH:+$PYTHONPATH:}$ROOT/src"
export TMPDIR="${TMPDIR:-/tmp}"
exec "$@"
