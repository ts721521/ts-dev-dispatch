"""Native worktree selection helpers; deletion is supplied by the caller."""

from pathlib import Path

import spawn


def worktree_candidate(root: str | Path, branch: str) -> Path:
    base = Path(root)
    if not base.is_absolute():
        raise RuntimeError("worktree operation failed") from None
    return base / spawn.worktree_dirname(branch)
if __name__ == "__main__":
    print("unsupported in the hidden-canary candidate", file=__import__("sys").stderr)
    raise SystemExit(2)
