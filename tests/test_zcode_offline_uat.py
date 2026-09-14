from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location(
    "zcode_offline_uat", ROOT / "tools/run_zcode_offline_uat.py"
)
uat = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = uat
SPEC.loader.exec_module(uat)
INPUT = ROOT / "docs/evidence/issue-008/input-a21c493.json"


def request_copy(root: Path, mutate=None) -> Path:
    value = json.loads(INPUT.read_text(encoding="utf-8"))
    value["run_id"] = str(uuid.uuid4())
    if mutate is not None:
        mutate(value)
    path = root / "input.json"
    path.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")
    return path


def candidate_copy(root: Path) -> Path:
    for relative in uat.VARIANTS.values():
        source = ROOT / relative
        shutil.copytree(source, root / relative)
    return root


def candidate_bytecode_dirs(repository: Path) -> list[Path]:
    return [
        path
        for relative in uat.VARIANTS.values()
        for path in (repository / relative / "candidate").rglob("__pycache__")
    ]


class OfflineUatTests(unittest.TestCase):
    def test_exact_candidate_run_passes_nine_gates_but_blocks_release(self) -> None:
        self.assertEqual(candidate_bytecode_dirs(ROOT), [])
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            output = ROOT / f".zcode-uat-test-{uuid.uuid4()}.json"
            self.assertFalse(output.exists())
            with mock.patch.object(uat, "_write_json") as write_json:
                result = uat.run(request_copy(directory), output)
            write_json.assert_called_once_with(output, result)
            self.assertFalse(output.exists())
        self.assertEqual(candidate_bytecode_dirs(ROOT), [])
        self.assertEqual(result["status"], "passed")
        self.assertEqual([item["name"] for item in result["gates"]], list(uat.GATES))
        self.assertTrue(all(item["warnings"] == [] for item in result["gates"]))
        self.assertEqual(result["release_acceptance"], "blocked")
        self.assertFalse(result["deployment_allowed"])
        self.assertEqual(
            result["bindings"]["candidate_source_commit"],
            "a21c49317f8cf751efed1ce81b1f1c139b933442",
        )
        self.assertEqual(
            result["bindings"]["shared_core_tree_sha256"],
            "44108600b22f9584a057bf89ab360097db0778d3f474066dbd013da775723144",
        )

    def test_snapshot_workspace_is_run_scoped_short_and_concurrency_safe(self) -> None:
        temp_root = Path(tempfile.gettempdir()).resolve()
        self.assertEqual(uat.SCRATCH_ROOT, temp_root)
        with tempfile.TemporaryDirectory(
            prefix="zcode-uat-snapshot-foreign-", dir=temp_root
        ) as foreign_temporary:
            foreign = Path(foreign_temporary).resolve()
            marker = foreign / "owned-by-other-run"
            marker.write_text("keep", encoding="utf-8")
            with uat._snapshot_workspace() as first_snapshot:
                first = first_snapshot.parent
                self.assertEqual(first.parent, temp_root)
                self.assertNotEqual(first, foreign)
                self.assertFalse(first.is_relative_to(ROOT.resolve()))
                first_snapshot.mkdir()
                with uat._snapshot_workspace() as second_snapshot:
                    second = second_snapshot.parent
                    self.assertNotEqual(second, first)
                    second_snapshot.mkdir()
                    self.assertTrue(first.exists())
                    self.assertTrue(foreign.exists())
                self.assertFalse(second.exists())
                self.assertTrue(first.exists())
                self.assertEqual(marker.read_text(encoding="utf-8"), "keep")
            self.assertFalse(first.exists())
            self.assertTrue(foreign.exists())
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep")

    def test_binding_mismatch_is_prerequisite_blocked_without_passed_gates(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            request = request_copy(
                directory,
                lambda value: value["candidates"]["native"].update(
                    manifest_sha256="0" * 64
                ),
            )
            output = ROOT / f".zcode-uat-test-{uuid.uuid4()}.json"
            self.assertFalse(output.exists())
            with mock.patch.object(uat, "_write_json") as write_json:
                result = uat.run(request, output)
            write_json.assert_called_once_with(output, result)
            self.assertFalse(output.exists())
        self.assertEqual(
            (result["status"], result["gates"], result["bindings"]), ("blocked", [], {})
        )
        self.assertEqual(result["pending"], ["candidate_prerequisite_binding"])

    def test_strict_ijson_rejects_nan_duplicate_surrogate_range_and_unknown_input(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for index, raw in enumerate(
                (b'{"x":NaN}', b'{"x":1,"x":2}', b'{"x":9007199254740992}')
            ):
                path = root / f"bad-{index}.json"
                path.write_bytes(raw)
                with self.assertRaises(uat.UatError):
                    uat._read_json(path)
            with self.assertRaises(uat.UatError):
                uat._ijson("\ud800")
            with self.assertRaises(uat.UatError):
                uat._ijson({"\ud800": True})
            value = json.loads(INPUT.read_text())
            value["command"] = ["forbidden"]
            with self.assertRaises(uat.UatError):
                uat._validate_request(value)

    def test_manifest_and_driver_result_are_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = candidate_copy(Path(temporary))
            release = repository / uat.VARIANTS["native"]
            shutil.copy2(
                ROOT / uat.VARIANTS["native"] / "candidate-manifest.json",
                release / "candidate-manifest.json",
            )
            shutil.copy2(
                ROOT / uat.VARIANTS["native"] / "provenance.json",
                release / "provenance.json",
            )
            manifest = json.loads((release / "candidate-manifest.json").read_text())
            manifest["unknown"] = True
            (release / "candidate-manifest.json").write_text(json.dumps(manifest))
            with self.assertRaisesRegex(uat.UatError, "candidate manifest"):
                uat._candidate_data(repository, "native")

    def test_candidate_source_commit_does_not_require_current_head(self) -> None:
        request = uat._validate_request(uat._read_json(INPUT))
        with mock.patch.object(uat, "_git_head", return_value="f" * 40):
            details = uat._manifest_gate(ROOT, request)
        self.assertEqual(
            details["candidate_source_commit"], request["candidate_source_commit"]
        )

    def test_candidate_source_commit_rejects_synchronized_core_and_declaration_tamper(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = candidate_copy(Path(temporary))
            subprocess.run(["git", "init", "-q"], cwd=repository, check=True)
            subprocess.run(
                ["git", "config", "core.autocrlf", "false"],
                cwd=repository,
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.email", "uat@example.invalid"],
                cwd=repository,
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Offline UAT"],
                cwd=repository,
                check=True,
            )
            subprocess.run(["git", "add", "platforms"], cwd=repository, check=True)
            subprocess.run(
                ["git", "commit", "-q", "-m", "candidate source"],
                cwd=repository,
                check=True,
            )
            commit = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=repository,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            core_paths = [
                "platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0/candidate/project/.zcode/skills/mb-dispatch/scripts/mb_dispatch_core/state.py",
                "platforms/zcode/mb-dispatch-any/candidates/0.2.0-dev.0/candidate/payload/mb_dispatch_core/state.py",
                "platforms/zcode/mb-dispatch-any/candidates/0.2.0-dev.0/candidate/payload/mb-dispatch/scripts/mb_dispatch_core/state.py",
                "platforms/zcode/mb-dispatch-any/candidates/0.2.0-dev.0/candidate/router-source/mb_dispatch_core/state.py",
            ]
            declaration_paths = [
                f"{relative}/{name}"
                for relative in uat.VARIANTS.values()
                for name in ("candidate-manifest.json", "provenance.json")
            ]
            for relative in (*core_paths, *declaration_paths):
                path = repository / relative
                path.write_bytes(path.read_bytes() + b"\n")
            with self.assertRaisesRegex(uat.UatError, "source commit"):
                uat._verify_candidate_source_commit(repository, commit)

    def test_actual_adapt_import_and_interface_breakage_fail(self) -> None:
        cases = (
            (
                "generic",
                "payload/adapt.py",
                '"""CapabilityMatrix StateStore all anchors only."""\n',
                uat._driver_adapt,
            ),
            (
                "native",
                "project/.zcode/skills/mb-dispatch/scripts/mb_dispatch_core/state.py",
                "raise RuntimeError('broken import')\n",
                uat._driver_unit,
            ),
            (
                "native",
                "project/.zcode/skills/mb-dispatch/scripts/hud.py",
                "def selftest_broken(): return True\n",
                uat._driver_selftest,
            ),
            (
                "native",
                "project/.zcode/skills/mb-dispatch/scripts/spawn.py",
                "def execute_route(*args, **kwargs): raise RuntimeError('broken')\n",
                uat._driver_unit,
            ),
            (
                "native",
                "project/.zcode/skills/mb-dispatch/scripts/appserver.py",
                "def record_status(*args, **kwargs): raise RuntimeError('broken')\n",
                uat._driver_unit,
            ),
        )
        for variant, relative, content, driver in cases:
            with (
                self.subTest(relative=relative),
                tempfile.TemporaryDirectory() as temporary,
            ):
                repository = candidate_copy(Path(temporary))
                (
                    repository / uat.VARIANTS[variant] / "candidate" / relative
                ).write_text(content, encoding="utf-8")
                with self.assertRaises(
                    (AttributeError, ImportError, RuntimeError, uat.UatError)
                ):
                    driver(repository)
                self.assertEqual(candidate_bytecode_dirs(repository), [])

    def test_router_arbitrary_runtime_error_is_not_a_blocked_contract(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = candidate_copy(Path(temporary))
            router = (
                repository
                / uat.VARIANTS["generic"]
                / "candidate/router-source/anyinit.py"
            )
            router.write_text(
                "ERROR='router operation blocked'\n"
                "def install(): raise RuntimeError(ERROR)\n"
                "def main(argv): raise RuntimeError(ERROR)\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(uat.UatError, "mutation was not blocked"):
                uat._driver_selftest(repository)

    def test_source_swap_after_snapshot_cannot_change_executed_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = candidate_copy(Path(temporary))
            request = uat._validate_request(uat._read_json(INPUT))
            manifest_details = uat._manifest_gate(ROOT, request)
            request_path = request_copy(repository)
            output = repository / "result.json"
            original_execute = uat._execute_snapshot_gates
            source_spawn = (
                repository
                / uat.VARIANTS["native"]
                / "candidate/project/.zcode/skills/mb-dispatch/scripts/spawn.py"
            )
            original = source_spawn.read_bytes()

            def execute_while_source_is_swapped(*args, **kwargs):
                source_spawn.write_text(
                    "def execute_route(*args, **kwargs): return None\n",
                    encoding="utf-8",
                )
                try:
                    return original_execute(*args, **kwargs)
                finally:
                    source_spawn.write_bytes(original)

            with (
                mock.patch.object(uat, "_manifest_gate", return_value=manifest_details),
                mock.patch.object(
                    uat,
                    "_execute_snapshot_gates",
                    side_effect=execute_while_source_is_swapped,
                ),
            ):
                result = uat.run(request_path, output, repository=repository)
            self.assertEqual(result["status"], "passed")
            self.assertEqual(source_spawn.read_bytes(), original)

    def test_snapshot_tamper_is_rejected_and_cleaned(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = candidate_copy(Path(temporary))
            request = uat._validate_request(uat._read_json(INPUT))
            manifest_details = uat._manifest_gate(ROOT, request)
            request_path = request_copy(repository)
            original_snapshot = uat._snapshot_candidates
            captured = []

            def tamper_snapshot(source, snapshot, bindings):
                original_snapshot(source, snapshot, bindings)
                captured.append(snapshot.parent)
                skill = (
                    snapshot
                    / uat.VARIANTS["native"]
                    / "candidate/project/.zcode/skills/mb-dispatch/SKILL.md"
                )
                skill.write_bytes(skill.read_bytes() + b"\n")

            with (
                mock.patch.object(uat, "_manifest_gate", return_value=manifest_details),
                mock.patch.object(
                    uat, "_snapshot_candidates", side_effect=tamper_snapshot
                ),
                self.assertRaisesRegex(uat.UatError, "pre-execution"),
            ):
                uat.run(request_path, repository / "result.json", repository=repository)
            self.assertTrue(captured)
            self.assertTrue(all(not path.exists() for path in captured))

    def test_wrong_location_skill_fails_real_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = candidate_copy(Path(temporary))
            candidate = repository / uat.VARIANTS["generic"] / "candidate"
            skill = candidate / "scan-root/mb-dispatch-any/SKILL.md"
            wrong = candidate / "wrong/SKILL.md"
            wrong.parent.mkdir()
            skill.replace(wrong)
            with (
                mock.patch.object(
                    uat,
                    "_git_head",
                    return_value="a21c49317f8cf751efed1ce81b1f1c139b933442",
                ),
                self.assertRaises(uat.UatError),
            ):
                uat._driver_discovery(repository)

    def test_output_is_exclusive_and_confined_to_repository(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            existing = Path(temporary) / "result.json"
            existing.write_text("old")
            with self.assertRaises(FileExistsError):
                uat._write_json(existing, {"new": True})
            with self.assertRaisesRegex(uat.UatError, "output escapes"):
                uat.run(INPUT, Path(temporary) / "outside.json")


if __name__ == "__main__":
    unittest.main()
