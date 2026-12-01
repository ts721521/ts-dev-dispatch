"""Run the repository checks that are portable to a clean Gitea Actions clone."""

from __future__ import annotations

import argparse
import compileall
import concurrent.futures
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if not __debug__:
    raise RuntimeError(
        "Optimized Python is unsupported: CI assertions must remain enabled"
    )
LOCAL_ONLY_TEST_MODULES = frozenset(
    {
        "test_activation",
        "test_activation_macos",
        "test_activation_windows",
        "test_codex_dispatch_runtime",
        "test_codex_project_init",
        "test_provider_routing",
        "test_state",
        "test_zcode_candidate_build",
        "test_zcode_candidate_discovery",
        "test_zcode_candidate_generic",
        "test_zcode_candidate_integration",
        "test_zcode_candidate_native",
        "test_zcode_migration_proposal",
        "test_zcode_migration_rehearsal",
        "test_zcode_migration_rehearsal_faults",
        "test_zcode_offline_uat",
        "test_zcode_offline_uat_faults",
        "test_zcode_release_artifacts",
    }
)
PORTABLE_TEST_MODULES = (
    "test_t1511_archive",
    "test_t1511_dispatch",
    "test_alignment_plan",
    "test_codex_c003_plan",
    "test_codex_config_ui",
    "test_codex_generic_release",
    "test_codex_model_check",
    "test_codex_dispatch_defaults",
    "test_codex_precheck_budget",
    "test_codex_spawn_routing",
    "test_codex_source_inventory",
    "test_gitea_pr_flow",
    "test_identity",
    "test_isolation_check",
    "test_packaging",
    "test_portable_ci",
    "test_source_identity",
    "test_ts_public_identity",
    "test_dispatch_preservation",
    "test_dispatch_boundaries",
    "test_patrol_preservation",
    "test_config_corpus_preservation",
    "test_hud_preservation",
    "test_zcode_lean_install",
    "test_zcode_skill_runtime",
)
PORTABLE_RELEASE_TEST = (
    "tests.test_zcode_release_artifacts.ZCodeReleaseArtifactTests."
    "test_tag_contract_names_an_offline_release_and_keeps_live_gates_pending"
)


HEAVY_MODULES_FIRST = (
    "test_config_corpus_preservation",
    "test_zcode_candidate_build",
    "test_codex_spawn_routing",
    "test_zcode_offline_uat",
    "test_t1511_archive",
    "test_codex_generic_release",
    "test_codex_config_ui",
    "test_zcode_migration_proposal",
    "test_codex_dispatch_runtime",
)


def _assert_all_modules_classified() -> None:
    discovered = {path.stem for path in (ROOT / "tests").glob("test_*.py")}
    classified = set(PORTABLE_TEST_MODULES) | set(LOCAL_ONLY_TEST_MODULES)
    assert discovered == classified, (
        "every test module must be explicitly classified for CI"
    )


def _schedule_targets(targets: list[str]) -> list[str]:
    priority = {f"tests.{name}": idx for idx, name in enumerate(HEAVY_MODULES_FIRST)}
    return sorted(targets, key=lambda target: (priority.get(target, len(priority)), target))


def portable_test_targets() -> list[str]:
    _assert_all_modules_classified()
    targets = [f"tests.{name}" for name in PORTABLE_TEST_MODULES]
    targets.append(PORTABLE_RELEASE_TEST)
    return targets


def all_test_targets() -> list[str]:
    _assert_all_modules_classified()
    ordered = [*PORTABLE_TEST_MODULES, *sorted(LOCAL_ONLY_TEST_MODULES)]
    return [f"tests.{name}" for name in ordered]


def _default_jobs() -> int:
    return max(1, min(8, os.cpu_count() or 4))


def _run_one_target(target: str, verbosity: int) -> tuple[str, int, float, str]:
    t0 = time.monotonic()
    command = [sys.executable, "-B", "-m", "unittest", target]
    if verbosity > 1:
        command.append("-v")
    with tempfile.TemporaryDirectory(prefix="mb-ci-codex-") as codex_home:
        env = {
            **os.environ,
            "CODEX_HOME": codex_home,
            "MDD_MAGPIE_EXE": "off",
            "TS_DISPATCH_HUB_DIR": "off",
        }
        result = subprocess.run(
            command,
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    elapsed = time.monotonic() - t0
    combined = (result.stdout or "") + (result.stderr or "")
    return target, result.returncode, elapsed, combined


def run_tests(
    verbosity: int = 2,
    *,
    include_local_only: bool = False,
    jobs: int | None = None,
    report_timings: bool = False,
) -> bool:
    targets = _schedule_targets(
        all_test_targets() if include_local_only else portable_test_targets()
    )
    max_workers = max(1, jobs if jobs is not None else _default_jobs())
    wall_t0 = time.monotonic()
    results: list[tuple[str, int, float, str]] = []
    if max_workers == 1 or len(targets) <= 1:
        for target in targets:
            results.append(_run_one_target(target, verbosity))
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [pool.submit(_run_one_target, target, verbosity) for target in targets]
            for fut in concurrent.futures.as_completed(futures):
                results.append(fut.result())
    wall_elapsed = time.monotonic() - wall_t0
    successful = True
    for target, rc, elapsed, output in sorted(results, key=lambda item: item[0]):
        if rc != 0:
            successful = False
            print(f"[FAIL] {target} ({elapsed:.2f}s)", file=sys.stderr)
            if output.strip():
                print(output.rstrip(), file=sys.stderr)
        elif verbosity > 1:
            print(f"[OK] {target} ({elapsed:.2f}s)")
    if report_timings or verbosity > 1:
        slowest = sorted(results, key=lambda item: item[2], reverse=True)[:8]
        top_str = ", ".join(f"{name.removeprefix('tests.')}={dt:.2f}s" for name, _, dt, _ in slowest)
        print(
            f"test timings: modules={len(results)} jobs={max_workers} "
            f"wall={wall_elapsed:.2f}s slowest=[{top_str}]"
        )
    return successful


def run_governance_selftest() -> bool:
    return (
        subprocess.run(
            [sys.executable, "tools/gitea_governance.py", "selftest"],
            cwd=ROOT,
            check=False,
        ).returncode
        == 0
    )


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
    parser.add_argument(
        "--base", help="Git ref used for committed diff whitespace checks"
    )
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument(
        "--skip-tests",
        action="store_true",
        help="skip portable unit tests when a broader suite already ran on this HEAD",
    )
    parser.add_argument(
        "--all-tests",
        action="store_true",
        help="run both portable and local-only test modules in parallel",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=None,
        help="parallel worker count for per-module test execution (default: min(8, cpu_count))",
    )
    parser.add_argument(
        "--timings",
        action="store_true",
        help="print total wall time and slowest test modules",
    )
    args = parser.parse_args()
    assert Path.cwd().resolve() == ROOT, "run from the repository root"
    if args.jobs is not None and args.jobs < 1:
        parser.error("--jobs must be >= 1")
    compiled = all(
        compileall.compile_dir(ROOT / name, quiet=1)
        for name in ("src", "tools", "tests")
    )
    tests_passed = True if args.skip_tests else run_tests(
        verbosity=1 if args.quiet else 2,
        include_local_only=args.all_tests,
        jobs=args.jobs,
        report_timings=args.timings,
    )
    governance_passed = run_governance_selftest()
    diff_passed = run_diff_check(args.base)
    tests_result = "skipped-after-full-suite" if args.skip_tests else str(tests_passed)
    print(
        f"portable CI: compile={compiled} tests={tests_result} "
        f"governance={governance_passed} diff={diff_passed}; "
        "local-only modules=" + ",".join(sorted(LOCAL_ONLY_TEST_MODULES))
    )
    raise SystemExit(
        0 if compiled and tests_passed and governance_passed and diff_passed else 1
    )


if __name__ == "__main__":
    main()
