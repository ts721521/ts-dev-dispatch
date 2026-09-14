"""Bounded production precheck for the native ZCode candidate."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from mb_dispatch_core import identity

ERROR = "precheck failed"
_REQUIRED = (
    "SKILL.md",
    "scripts/mb_dispatch_core/identity.py",
    "scripts/mb_dispatch_core/state.py",
    "scripts/mb_dispatch_core/provider_routing.py",
)


@dataclass(frozen=True, slots=True)
class PrecheckResult:
    required_files: tuple[str, ...]
    probes_run: int


def candidate_precheck(skill_root: str | Path) -> bool:
    root = Path(skill_root)
    return root.is_absolute() and all((root / relative).is_file() for relative in _REQUIRED)


def run_precheck(
    matrix: identity.CapabilityMatrix,
    skill_root: str | Path,
    *,
    probes: Iterable[Callable[[], bool]] = (),
    now: object = None,
) -> PrecheckResult:
    if not isinstance(matrix, identity.CapabilityMatrix) or not candidate_precheck(skill_root):
        raise RuntimeError(ERROR) from None
    try:
        matrix.require_verified(now=now)
        count = 0
        for probe in probes:
            if not callable(probe) or probe() is not True:
                raise RuntimeError(ERROR) from None
            count += 1
    except (identity.CapabilityError, RuntimeError, TypeError, ValueError, OSError):
        raise RuntimeError(ERROR) from None
    return PrecheckResult(_REQUIRED, count)


def _probe(raw: str, skill_root: Path) -> dict[str, object]:
    try:
        argv = json.loads(raw)
        if (not isinstance(argv, list) or not argv
                or any(not isinstance(item, str) or not item for item in argv)):
            raise RuntimeError(ERROR)
        completed = subprocess.run(tuple(argv), cwd=skill_root, text=True,
            capture_output=True, check=False, timeout=120)
        lines = completed.stdout.splitlines()
        value = json.loads(lines[-1]) if lines else None
        if completed.returncode != 0 or not isinstance(value, dict):
            raise RuntimeError(ERROR)
        if (value.get("red") is not False or value.get("chain") not in {"full", "exempt"}
                or value.get("t3_bound") not in {True, "not-required"}):
            raise RuntimeError(ERROR)
        return value
    except Exception:  # noqa: BLE001 - CLI probe boundary emits one fixed error
        raise RuntimeError(ERROR) from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="precheck.py")
    commands = parser.add_subparsers(dest="command", required=True)
    issue = commands.add_parser(
        "issue", description="Run bounded, structured probes for one issue candidate."
    )
    issue.add_argument("number", type=int)
    issue.add_argument("--skill-root", required=True, type=Path)
    issue.add_argument("--probe-argv-json", action="append", required=True,
        help=("Repeatable JSON string array. Each probe runs once in --skill-root and "
              "must end stdout with JSON {red:false,chain:full|exempt,"
              "t3_bound:true|not-required}."))
    args = parser.parse_args(argv)
    try:
        root = args.skill_root.resolve(strict=True)
        if args.number < 1 or not candidate_precheck(root):
            raise RuntimeError(ERROR)
        values = [_probe(raw, root) for raw in args.probe_argv_json]
        result = {"issue": args.number, "red": False,
                  "chain": "full" if any(v["chain"] == "full" for v in values) else "exempt",
                  "t3_bound": (True if any(v["t3_bound"] is True for v in values)
                               else "not-required"), "probes_run": len(values)}
        print(json.dumps(result, sort_keys=True, separators=(",", ":")))
        return 0
    except Exception:  # noqa: BLE001 - CLI boundary emits one fixed error
        print(ERROR, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
