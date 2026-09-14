"""Bounded capability precheck for the generic ZCode candidate."""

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
_REQUIRED = ("SKILL.template.md", "scripts/mb_dispatch_core/identity.py",
             "scripts/mb_dispatch_core/state.py",
             "scripts/mb_dispatch_core/provider_routing.py")


@dataclass(frozen=True, slots=True)
class PrecheckResult:
    probes_run: int


def require_verified(matrix, *, now=None):
    if not isinstance(matrix, identity.CapabilityMatrix):
        raise TypeError(ERROR)
    try:
        matrix.require_verified(now=now)
    except identity.CapabilityError:
        raise RuntimeError(ERROR) from None
    return True


def run_precheck(
    matrix: identity.CapabilityMatrix,
    *,
    probes: Iterable[Callable[[], bool]] = (),
    now=None,
) -> PrecheckResult:
    try:
        require_verified(matrix, now=now)
        count = 0
        for probe in probes:
            if not callable(probe) or probe() is not True:
                raise RuntimeError(ERROR) from None
            count += 1
        return PrecheckResult(count)
    except (RuntimeError, TypeError, ValueError, OSError):
        raise RuntimeError(ERROR) from None


def main(argv=None):
    parser = argparse.ArgumentParser(prog="precheck.py")
    commands = parser.add_subparsers(dest="command", required=True)
    issue = commands.add_parser("issue", description="Run bounded structured issue probes.")
    issue.add_argument("number", type=int)
    issue.add_argument("--skill-root", required=True, type=Path)
    issue.add_argument("--probe-argv-json", action="append", required=True,
        help=("Repeatable JSON string array. Each probe must exit zero and end stdout "
              "with JSON {red:false,chain:full|exempt,t3_bound:true|not-required}."))
    args = parser.parse_args(argv)
    try:
        root = args.skill_root.resolve(strict=True)
        if args.number < 1 or any(not (root / item).is_file() for item in _REQUIRED):
            raise RuntimeError(ERROR)
        values = []
        for raw in args.probe_argv_json:
            command = json.loads(raw)
            if not isinstance(command, list) or not command or any(
                    not isinstance(item, str) or not item for item in command):
                raise RuntimeError(ERROR)
            completed = subprocess.run(tuple(command), cwd=root, text=True,
                capture_output=True, check=False, timeout=120)
            lines = completed.stdout.splitlines()
            value = json.loads(lines[-1]) if lines else None
            if (completed.returncode != 0 or not isinstance(value, dict)
                    or value.get("red") is not False
                    or value.get("chain") not in {"full", "exempt"}
                    or value.get("t3_bound") not in {True, "not-required"}):
                raise RuntimeError(ERROR)
            values.append(value)
        print(json.dumps({"issue": args.number, "red": False,
            "chain": "full" if any(v["chain"] == "full" for v in values) else "exempt",
            "t3_bound": True if any(v["t3_bound"] is True for v in values) else "not-required",
            "probes_run": len(values)}, sort_keys=True, separators=(",", ":")))
        return 0
    except Exception:  # noqa: BLE001 - CLI boundary emits one fixed error
        print(ERROR, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
