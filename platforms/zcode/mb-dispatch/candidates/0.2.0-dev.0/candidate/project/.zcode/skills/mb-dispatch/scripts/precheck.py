"""Native candidate precheck without live reads."""

from pathlib import Path


def candidate_precheck(skill_root: str | Path) -> bool:
    root = Path(skill_root)
    required = (
        root / "SKILL.md",
        root / "scripts/mb_dispatch_core/identity.py",
        root / "scripts/mb_dispatch_core/state.py",
        root / "scripts/mb_dispatch_core/provider_routing.py",
    )
    return root.is_absolute() and all(path.is_file() for path in required)
