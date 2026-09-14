"""Run the repository checks that are portable to a clean Gitea Actions clone."""

from __future__ import annotations

import argparse
import compileall
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if not __debug__:
    raise RuntimeError("Optimized Python is unsupported: CI assertions must remain enabled")
CLEAN_CLONE_EXCLUDED_TESTS = frozenset(
    {
        "test_zcode_candidate_build",
        "test_zcode_candidate_discovery",
        "test_zcode_candidate_integration",
        "test_zcode_migration_proposal",
        "test_zcode_migration_rehearsal",
        "test_zcode_migration_rehearsal_faults",
        "test_zcode_offline_uat",
        "test_zcode_offline_uat_faults",
        "test_zcode_release_artifacts",
    }
)
PORTABLE_RELEASE_TEST = (
    "tests.test_zcode_release_artifacts.ZCodeReleaseArtifactTests."
    "test_tag_contract_names_an_offline_release_and_keeps_live_gates_pending"
)
PY310_UNITTEST_BOOTSTRAP = """
import sys
import typing
import unittest
if not hasattr(typing, "Self"):
    typing.Self = typing.TypeVar("Self")
suite = unittest.defaultTestLoader.loadTestsFromName(sys.argv[1])
result = unittest.TextTestRunner(verbosity=2 if len(sys.argv) > 2 else 1).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
"""


def portable_test_targets() -> list[str]:
    targets = [
        f"tests.{path.stem}"
        for path in sorted((ROOT / "tests").glob("test_*.py"))
        if path.stem not in CLEAN_CLONE_EXCLUDED_TESTS
    ]
    targets.append(PORTABLE_RELEASE_TEST)
    return targets


def run_tests(verbosity: int = 2) -> bool:
    successful = True
    for name in portable_test_targets():
        if sys.version_info < (3, 11):
            command = [sys.executable, "-B", "-c", PY310_UNITTEST_BOOTSTRAP, name]
        else:
            command = [sys.executable, "-B", "-m", "unittest", name]
        if verbosity > 1:
            command.append("-v")
        result = subprocess.run(command, cwd=ROOT, check=False)
        successful = successful and result.returncode == 0
    return successful


def run_diff_check(base: str | None) -> bool:
    if not base:
        return True
    merge_base = subprocess.run(
        ["git", "merge-base", base, "HEAD"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if merge_base.returncode:
        print(f"unable to resolve merge base for {base}", file=sys.stderr)
        return False
    return (
        subprocess.run(
            ["git", "diff", "--check", f"{merge_base.stdout.strip()}..HEAD"],
            cwd=ROOT,
            check=False,
        ).returncode
        == 0
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", help="Git ref used for committed diff whitespace checks")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    assert Path.cwd().resolve() == ROOT, "run from the repository root"
    compiled = all(
        compileall.compile_dir(ROOT / name, quiet=1)
        for name in ("src", "tools", "tests")
    )
    tests_passed = run_tests(verbosity=1 if args.quiet else 2)
    diff_passed = run_diff_check(args.base)
    print(
        f"portable CI: compile={compiled} tests={tests_passed} diff={diff_passed}; "
        "excluded exact-artifact modules="
        + ",".join(sorted(CLEAN_CLONE_EXCLUDED_TESTS))
    )
    raise SystemExit(0 if compiled and tests_passed and diff_passed else 1)


if __name__ == "__main__":
    main()
