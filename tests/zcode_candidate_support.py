from __future__ import annotations

import subprocess
from pathlib import Path

CANONICAL_ZIP_RELATIVE = Path(
    ".local-only/baseline/20260913T123720Z-69ca546a/"
    "mb-dispatch-generic-20260913.zip"
)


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
    candidate = (root / CANONICAL_ZIP_RELATIVE).resolve(strict=True)
    if not candidate.is_relative_to(root) or not candidate.is_file():
        raise RuntimeError("canonical ZIP evidence unavailable")
    return candidate
