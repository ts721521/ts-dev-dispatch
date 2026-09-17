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
# Sibling of the repo — not inside ROOT (UAT forbids scratch under the repo)
# and not under macOS /private/var/folders (source_identity rejects "private").
export TMPDIR="$(cd "$ROOT/.." && pwd)/.mb-dispatch-pytest-tmp"
mkdir -p "$TMPDIR" "$ROOT/.local-only/baseline"
"$ROOT/.venv/bin/python" "$ROOT/tools/materialize_canonical_zip.py" >/dev/null
exec "$@"
