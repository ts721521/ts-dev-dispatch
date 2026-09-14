from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

CANONICAL_ZIP_RELATIVE = Path(
    ".local-only/baseline/20260913T123720Z-69ca546a/"
    "mb-dispatch-generic-20260913.zip"
)


def _materialize(root: Path) -> None:
    script = root / "tools/materialize_canonical_zip.py"
    if not script.is_file():
        return
    spec = importlib.util.spec_from_file_location("materialize_canonical_zip", script)
    if spec is None or spec.loader is None:
        return
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.main()


def canonical_zip(repository: Path) -> Path:
    """Resolve private baseline evidence through the Git common repository."""
    result = subprocess.run(
        ["git", "rev-parse", "--git-common-dir"],
        cwd=repository,
        capture_output=True,
        check=False,
        shell=False,
        text=True,
    )
    if result.returncode or not result.stdout.strip():
        raise RuntimeError("Git common repository unavailable")
    common = Path(result.stdout.strip())
    if not common.is_absolute():
        common = repository / common
    common = common.resolve(strict=True)
    if common.name != ".git" or not common.is_dir():
        raise RuntimeError("invalid Git common repository")
    root = common.parent.resolve(strict=True)
    _materialize(root)
    candidate = (root / CANONICAL_ZIP_RELATIVE).resolve(strict=True)
    if not candidate.is_relative_to(root) or not candidate.is_file():
        raise RuntimeError("canonical ZIP evidence unavailable")
    return candidate
