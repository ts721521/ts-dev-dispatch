#!/usr/bin/env bash
# Bootstrap a macOS/Linux Python 3.12+ venv for local/full-suite and gitea_pr_flow.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

pick_python() {
  local c
  for c in python3.12 python3.13 python3 "${PYTHON:-}"; do
    [[ -z "$c" ]] && continue
    if command -v "$c" >/dev/null 2>&1; then
      if "$c" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)'; then
        command -v "$c"
        return 0
      fi
    fi
  done
  # Homebrew on Apple Silicon
  for c in /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.13 /usr/local/bin/python3.12; do
    if [[ -x "$c" ]] && "$c" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)'; then
      echo "$c"
      return 0
    fi
  done
  echo "error: need Python >= 3.12 (system python3 is often 3.9 on macOS)" >&2
  echo "hint: brew install python@3.12" >&2
  exit 1
}

PY="$(pick_python)"
echo "using $PY ($("$PY" -c 'import sys; print(sys.version.split()[0])'))"

if [[ ! -d .venv ]]; then
  "$PY" -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install -U pip
python -m pip install -r requirements-dev.txt

# Shebang files that ruff EXE001 expects to be executable
for f in tools/*.py; do
  if head -1 "$f" | grep -q '^#!'; then
    chmod +x "$f"
  fi
done

mkdir -p .local-only/baseline
export TMPDIR="$(cd "$ROOT/.." && pwd)/.mb-dispatch-pytest-tmp"
mkdir -p "$TMPDIR"
python tools/materialize_canonical_zip.py

cat > .local-only/README.md << 'EOF'
Canonical ZIP location (gitignored):

  .local-only/baseline/20260913T123720Z-69ca546a/mb-dispatch-generic-20260913.zip

`tools/materialize_canonical_zip.py` (also run by pytest via tests/conftest.py):
1. Uses the historical capture when its exact SHA-256 is available
2. Otherwise rebuilds a deterministic ZIP from tracked sources/legacy members
   and writes REBUILT.json so the local suite can pin the rebuilt digest

Set TMPDIR to the sibling directory `../.mb-dispatch-pytest-tmp` (not inside
the repo, and not macOS /private/var/folders) so source_identity and offline
UAT path contracts both hold.
EOF

echo
echo "OK. Activate with:"
echo "  source $ROOT/.venv/bin/activate"
echo "  export PYTHONPATH=src TMPDIR=$(cd "$ROOT/.." && pwd)/.mb-dispatch-pytest-tmp"
echo
echo "Then:"
echo "  python tools/gitea_pr_flow.py submit --head codex/<branch> --title '...' --body-file <file>"
echo "  # or: pytest -q -p no:cacheprovider tests"
