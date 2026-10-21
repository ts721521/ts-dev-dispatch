"""Public read-only catalog audit; shared with the actual spawn gate."""
import json
import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "pkg/mb-dispatch/scripts"))
_audit = runpy.run_path(str(Path(__file__).parent / "pkg/mb-dispatch/scripts/model_check.py"))
inspect_models = _audit["inspect_models"]
require_models = _audit["require_models"]
runtime = _audit["runtime"]
sys.path.pop(0)

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps(inspect_models(runtime.codex_home()), ensure_ascii=False, indent=2))
