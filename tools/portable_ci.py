"""Run the repository checks that are portable to a clean Gitea Actions clone."""

from __future__ import annotations

import argparse
import ast
import compileall
import concurrent.futures
import os
import shutil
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
    "test_desktop_hub_auto_update",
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
SHARDED_HEAVY_MODULES = frozenset(
    {
        "test_zcode_candidate_build",
        "test_config_corpus_preservation",
        "test_codex_spawn_routing",
        "test_codex_generic_release",
        "test_codex_config_ui",
        "test_t1511_archive",
        "test_zcode_offline_uat",
    }
)
DEFAULT_SHARD_SIZE = 4
ALL_MODULES = frozenset(PORTABLE_TEST_MODULES) | LOCAL_ONLY_TEST_MODULES
ZCODE_TEST_MODULES = frozenset(m for m in ALL_MODULES if m.startswith("test_zcode_"))
CODEX_TEST_MODULES = frozenset(
    {
        *(m for m in ALL_MODULES if m.startswith("test_codex_")),
        "test_config_corpus_preservation",
        "test_dispatch_preservation",
        "test_dispatch_boundaries",
        "test_patrol_preservation",
        "test_hud_preservation",
        "test_t1511_archive",
        "test_t1511_dispatch",
    }
)
SHARED_TEST_MODULES = ALL_MODULES - ZCODE_TEST_MODULES - CODEX_TEST_MODULES
CODEX_SCRIPTS_REL = "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"


def _assert_all_modules_classified() -> None:
    discovered = {path.stem for path in (ROOT / "tests").glob("test_*.py")}
    classified = set(PORTABLE_TEST_MODULES) | set(LOCAL_ONLY_TEST_MODULES)
    assert discovered == classified, (
        "every test module must be explicitly classified for CI"
    )


def _schedule_targets(targets: list[str]) -> list[str]:
    priority = {f"tests.{name}": idx for idx, name in enumerate(HEAVY_MODULES_FIRST)}
    return sorted(targets, key=lambda target: (priority.get(target, len(priority)), target))


def _is_unittest_testcase_base(node: ast.expr) -> bool:
    if isinstance(node, ast.Name) and node.id == "TestCase":
        return True
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "unittest"
        and node.attr == "TestCase"
    )


def _discover_shardable_methods(mod_name: str) -> list[str] | None:
    mod_path = ROOT / "tests" / f"{mod_name}.py"
    if not mod_path.is_file():
        return None
    tree = ast.parse(mod_path.read_text(encoding="utf-8"), filename=str(mod_path))
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in {
            "setUpModule",
            "tearDownModule",
        }:
            return None
    methods: list[str] = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        test_fns = [
            item.name
            for item in node.body
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            and item.name.startswith("test")
        ]
        if not test_fns:
            continue
        if not node.bases or not all(_is_unittest_testcase_base(base) for base in node.bases):
            return None
        for item in node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name in {
                "setUpClass",
                "tearDownClass",
            }:
                return None
        for fn_name in test_fns:
            methods.append(f"tests.{mod_name}.{node.name}.{fn_name}")
    return methods or None


def _expand_target_units(
    targets: list[str], *, shard_size: int = DEFAULT_SHARD_SIZE
) -> list[tuple[str, list[str]]]:
    units: list[tuple[str, list[str]]] = []
    for target in targets:
        if target.startswith("tests.") and target.count(".") == 1:
            mod_name = target.removeprefix("tests.")
            if mod_name in SHARDED_HEAVY_MODULES:
                methods = _discover_shardable_methods(mod_name)
                if methods and len(methods) > shard_size:
                    chunks = [
                        methods[idx : idx + shard_size]
                        for idx in range(0, len(methods), shard_size)
                    ]
                    total = len(chunks)
                    for idx, chunk in enumerate(chunks, 1):
                        units.append((f"{target}[{idx}/{total}]", chunk))
                    continue
        units.append((target, [target]))
    return units


def _schedule_units(
    units: list[tuple[str, list[str]]]
) -> list[tuple[str, list[str]]]:
    priority = {f"tests.{name}": idx for idx, name in enumerate(HEAVY_MODULES_FIRST)}
    return sorted(
        units,
        key=lambda item: (priority.get(item[0].split("[", 1)[0], len(priority)), item[0]),
    )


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
    return max(1, min(12, os.cpu_count() or 4))


def _run_one_unit(
    label: str, unit_targets: list[str], verbosity: int
) -> tuple[str, int, float, str]:
    t0 = time.monotonic()
    command = [sys.executable, "-B", "-m", "unittest", *unit_targets]
    if verbosity > 1:
        command.append("-v")
    with tempfile.TemporaryDirectory(prefix="mb-ci-codex-") as codex_home:
        env = {
            **os.environ,
            "CODEX_HOME": codex_home,
            "MDD_MAGPIE_EXE": "off",
            "TS_DISPATCH_HUB_DIR": "off",
            "TS_DISPATCH_NO_GUARDIAN": "1",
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
    return label, result.returncode, elapsed, combined


def _run_one_target(target: str, verbosity: int) -> tuple[str, int, float, str]:
    return _run_one_unit(target, [target], verbosity)


def run_tests(
    verbosity: int = 2,
    *,
    include_local_only: bool = False,
    jobs: int | None = None,
    report_timings: bool = False,
    targets: list[str] | None = None,
    shard_heavy: bool = True,
) -> bool:
    raw_targets = (
        list(targets)
        if targets is not None
        else (all_test_targets() if include_local_only else portable_test_targets())
    )
    expanded = (
        _expand_target_units(raw_targets)
        if shard_heavy
        else [(target, [target]) for target in raw_targets]
    )
    units = _schedule_units(expanded)
    max_workers = max(1, jobs if jobs is not None else _default_jobs())
    wall_t0 = time.monotonic()
    results: list[tuple[str, int, float, str]] = []
    if max_workers == 1 or len(units) <= 1:
        for label, unit_targets in units:
            results.append(_run_one_unit(label, unit_targets, verbosity))
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [
                pool.submit(_run_one_unit, label, unit_targets, verbosity)
                for label, unit_targets in units
            ]
            for fut in concurrent.futures.as_completed(futures):
                results.append(fut.result())
    wall_elapsed = time.monotonic() - wall_t0
    successful = True
    for label, rc, elapsed, output in sorted(results, key=lambda item: item[0]):
        if rc != 0:
            successful = False
            print(f"[FAIL] {label} ({elapsed:.2f}s)", file=sys.stderr)
            if output.strip():
                print(output.rstrip(), file=sys.stderr)
        elif verbosity > 1:
            print(f"[OK] {label} ({elapsed:.2f}s)")
    if report_timings or verbosity > 1:
        slowest = sorted(results, key=lambda item: item[2], reverse=True)[:8]
        top_str = ", ".join(
            f"{name.removeprefix('tests.')}={dt:.2f}s" for name, _, dt, _ in slowest
        )
        print(
            f"test timings: units={len(results)} jobs={max_workers} "
            f"wall={wall_elapsed:.2f}s slowest=[{top_str}]"
        )
    return successful


def _collect_changed_paths(base: str | None) -> list[str] | None:
    effective_base = base or "main"
    merge_base = subprocess.run(
        ["git", "merge-base", effective_base, "HEAD"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if merge_base.returncode != 0:
        return None
    base_sha = merge_base.stdout.strip()
    commands = (
        ["git", "-c", "core.quotepath=false", "diff", "--name-only", f"{base_sha}..HEAD"],
        ["git", "-c", "core.quotepath=false", "diff", "--name-only", "HEAD"],
        ["git", "-c", "core.quotepath=false", "ls-files", "--others", "--exclude-standard"],
    )
    changed: set[str] = set()
    for cmd in commands:
        proc = subprocess.run(
            cmd,
            cwd=ROOT,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            return None
        for line in proc.stdout.splitlines():
            clean = line.strip().replace("\\", "/")
            if clean:
                changed.add(clean)
    return sorted(changed)


def select_changed_targets(
    changed_paths: list[str] | None,
) -> tuple[list[str], bool]:
    _assert_all_modules_classified()
    if not changed_paths:
        return all_test_targets(), True
    need_codex = False
    need_zcode = False
    touches_codex = False
    explicit: set[str] = set()
    for path in changed_paths:
        if path.startswith("platforms/codex/"):
            need_codex = True
            touches_codex = True
        elif path.startswith("platforms/zcode/"):
            need_zcode = True
        elif path.startswith("tests/test_") and path.endswith(".py"):
            stem = Path(path).stem
            if stem in ALL_MODULES:
                explicit.add(stem)
            if "codex" in stem or stem == "test_config_corpus_preservation":
                touches_codex = True
        elif path == "tools/portable_ci.py":
            explicit.update({"test_portable_ci", "test_gitea_pr_flow"})
        elif path in {"tools/gitea_pr_flow.py", "tools/gitea_governance.py"}:
            explicit.update({"test_gitea_pr_flow", "test_portable_ci"})
        elif path == "tools/isolation_check.py":
            explicit.add("test_isolation_check")
        elif path == "tools/alignment_plan.py":
            explicit.add("test_alignment_plan")
        elif path == "tools/source_identity.py":
            explicit.update(
                {"test_source_identity", "test_identity", "test_ts_public_identity"}
            )
        elif path == "tools/source_audit.py":
            need_zcode = True
        elif path.startswith("tools/") and "codex" in Path(path).name:
            need_codex = True
            touches_codex = True
        elif path.startswith("tools/") and "zcode" in Path(path).name:
            need_zcode = True
        elif path in {"AGENTS.md", "README.md", "CHANGELOG.md"} or path.startswith("docs/"):
            explicit.update(
                {
                    "test_source_identity",
                    "test_identity",
                    "test_ts_public_identity",
                    "test_alignment_plan",
                }
            )
        else:
            need_codex = True
            need_zcode = True
            touches_codex = True
    selected = set(explicit)
    if need_codex:
        selected |= CODEX_TEST_MODULES | SHARED_TEST_MODULES
    if need_zcode:
        selected |= ZCODE_TEST_MODULES | SHARED_TEST_MODULES
    if not selected:
        selected |= SHARED_TEST_MODULES
    return [f"tests.{name}" for name in sorted(selected)], touches_codex


def _preferred_ruff() -> str:
    found = shutil.which("ruff")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / ("ruff.exe" if os.name == "nt" else "ruff")
    return str(local) if local.is_file() else "ruff"


def run_ruff_check() -> bool:
    return (
        subprocess.run(
            [_preferred_ruff(), "check", "src", "tools", "tests", CODEX_SCRIPTS_REL],
            cwd=ROOT,
            check=False,
        ).returncode
        == 0
    )


def run_codex_ui_self_check() -> bool:
    return (
        subprocess.run(
            [sys.executable, f"{CODEX_SCRIPTS_REL}/config_ui.py", "--self-check"],
            cwd=ROOT,
            check=False,
        ).returncode
        == 0
    )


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
        "--base", help="Git ref used for committed diff whitespace and changed-file checks"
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
        "--changed-only",
        action="store_true",
        help="run only test modules affected by changes since --base (default: main)",
    )
    parser.add_argument(
        "--preflight",
        action="store_true",
        help="run one-command pre-review gate: compileall, ruff, changed-only tests, governance, diff, and real-host config_ui --self-check when Codex files changed",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=None,
        help="parallel worker count for test execution (default: min(12, cpu_count))",
    )
    parser.add_argument(
        "--timings",
        action="store_true",
        help="print total wall time and slowest test units",
    )
    args = parser.parse_args()
    assert Path.cwd().resolve() == ROOT, "run from the repository root"
    if args.jobs is not None and args.jobs < 1:
        parser.error("--jobs must be >= 1")
    effective_base = args.base or ("main" if (args.changed_only or args.preflight) else None)
    compiled = all(
        compileall.compile_dir(ROOT / name, quiet=1)
        for name in ("src", "tools", "tests", CODEX_SCRIPTS_REL)
    )
    selected_targets: list[str] | None = None
    touches_codex = True
    if (args.changed_only or args.preflight) and not args.all_tests:
        selected_targets, touches_codex = select_changed_targets(
            _collect_changed_paths(effective_base)
        )
    tests_passed = (
        True
        if args.skip_tests
        else run_tests(
            verbosity=1 if args.quiet else 2,
            include_local_only=args.all_tests,
            jobs=args.jobs,
            report_timings=args.timings,
            targets=selected_targets,
        )
    )
    governance_passed = run_governance_selftest()
    diff_passed = run_diff_check(effective_base)
    ruff_passed = run_ruff_check() if args.preflight else True
    ui_self_check_passed = (
        run_codex_ui_self_check() if (args.preflight and touches_codex) else True
    )
    tests_result = "skipped-after-full-suite" if args.skip_tests else str(tests_passed)
    if args.preflight:
        ui_label = str(ui_self_check_passed) if touches_codex else "skipped"
        print(
            f"preflight CI: compile={compiled} ruff={ruff_passed} tests={tests_result} "
            f"governance={governance_passed} diff={diff_passed} ui_self_check={ui_label}"
        )
    else:
        print(
            f"portable CI: compile={compiled} tests={tests_result} "
            f"governance={governance_passed} diff={diff_passed}; "
            "local-only modules=" + ",".join(sorted(LOCAL_ONLY_TEST_MODULES))
        )
    all_ok = (
        compiled
        and tests_passed
        and governance_passed
        and diff_passed
        and ruff_passed
        and ui_self_check_passed
    )
    raise SystemExit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
