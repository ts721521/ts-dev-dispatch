from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_zcode_offline_uat import (
    INPUT,
    ROOT,
    candidate_bytecode_dirs,
    candidate_copy,
    uat,
)

BINDINGS = json.loads(INPUT.read_text())["candidates"]


class OfflineUatFaultTests(unittest.TestCase):
    def test_real_candidate_fault_driver_exercises_all_domains(self) -> None:
        self.assertEqual(candidate_bytecode_dirs(ROOT), [])
        result = uat._run_driver(ROOT, "fault_uat", BINDINGS, 120)
        self.assertEqual(set(result), uat.DRIVER_DETAIL_KEYS["fault_uat"])
        self.assertEqual(set(result.values()), {"passed"})
        self.assertEqual(candidate_bytecode_dirs(ROOT), [])

    def test_direct_real_driver_and_fresh_candidate_copy_never_write_bytecode(
        self,
    ) -> None:
        self.assertEqual(candidate_bytecode_dirs(ROOT), [])
        details = uat._run_driver(ROOT, "unit", BINDINGS, 120)
        self.assertEqual(details["route_outcome"], "selected")
        self.assertEqual(candidate_bytecode_dirs(ROOT), [])
        with tempfile.TemporaryDirectory() as temporary:
            repository = candidate_copy(Path(temporary))
            uat._driver_unit(repository)
            uat._driver_selftest(repository)
            self.assertEqual(candidate_bytecode_dirs(repository), [])

    def test_nonzero_timeout_missing_and_fake_pass_are_hard_failures(self) -> None:
        effects = (
            (
                lambda *args, **kwargs: subprocess.CompletedProcess(
                    args[0], 17, b"", b"crash"
                ),
                "non-zero",
            ),
            (subprocess.TimeoutExpired([], 1), "timeout"),
            (
                lambda *args, **kwargs: subprocess.CompletedProcess(
                    args[0], 0, b"PASS\n", b""
                ),
                "result missing",
            ),
        )
        for effect, message in effects:
            with (
                self.subTest(message=message),
                mock.patch.object(uat.subprocess, "run", side_effect=effect),
                self.assertRaisesRegex(uat.UatError, message),
            ):
                uat._run_driver(ROOT, "unit", BINDINGS, 1)

    def test_wrong_nonce_tree_driver_hash_warning_and_unknown_result_fail(self) -> None:
        mutations = (
            lambda value: value.update(nonce="forged"),
            lambda value: value.update(
                candidate_bindings={
                    "native": {**BINDINGS["native"], "candidate_tree_sha256": "0" * 64},
                    "generic": BINDINGS["generic"],
                }
            ),
            lambda value: value.update(driver_sha256="0" * 64),
            lambda value: value.update(warnings=["ignore"]),
            lambda value: value.update(unknown=True),
        )
        for mutate in mutations:

            def fake(
                command: list[str],
                mutation=mutate,
                **kwargs: object,
            ) -> subprocess.CompletedProcess:
                del kwargs
                value = {
                    "schema_version": 1,
                    "gate": command[5],
                    "nonce": command[6],
                    "status": "passed",
                    "warnings": [],
                    "candidate_bindings": json.loads(command[9]),
                    "driver_sha256": uat._file_sha(Path(command[3])),
                    "details": {
                        "required_callables": 6,
                        "native_candidate": "candidate",
                        "route_outcome": "selected",
                        "appserver_status": "completed",
                        "actual_provider": "provider",
                    },
                }
                mutation(value)
                Path(command[8]).write_text(json.dumps(value), encoding="utf-8")
                return subprocess.CompletedProcess(command, 0, b"", b"")

            with (
                self.subTest(mutation=mutate),
                mock.patch.object(uat.subprocess, "run", side_effect=fake),
                self.assertRaises(uat.UatError),
            ):
                uat._run_driver(ROOT, "unit", BINDINGS, 1)

    def test_driver_rejects_incomplete_fault_details(self) -> None:
        def fake(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
            del kwargs
            Path(command[8]).write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "gate": command[5],
                        "nonce": command[6],
                        "status": "passed",
                        "warnings": [],
                        "candidate_bindings": json.loads(command[9]),
                        "driver_sha256": uat._file_sha(Path(command[3])),
                        "details": {"pointer_replacement": "passed"},
                    }
                )
            )
            return subprocess.CompletedProcess(command, 0, b"", b"")

        with (
            mock.patch.object(uat.subprocess, "run", side_effect=fake),
            self.assertRaisesRegex(uat.UatError, "binding mismatch"),
        ):
            uat._run_driver(ROOT, "fault_uat", BINDINGS, 1)

    def test_parent_rejects_zero_hash_and_post_worker_candidate_races(self) -> None:
        zero = {
            **BINDINGS,
            "native": {**BINDINGS["native"], "candidate_tree_sha256": "0" * 64},
        }
        with self.assertRaisesRegex(uat.UatError, "pre-execution"):
            uat._run_driver(ROOT, "unit", zero, 1)

        for relative in (
            "candidate/project/.zcode/skills/mb-dispatch/SKILL.md",
            "candidate-manifest.json",
        ):
            with self.subTest(relative=relative), tempfile.TemporaryDirectory() as tmp:
                repository = candidate_copy(Path(tmp))

                def fake(
                    command: list[str],
                    repository_root=repository,
                    changed_relative=relative,
                    **kwargs: object,
                ) -> subprocess.CompletedProcess:
                    del kwargs
                    details = {
                        "required_callables": 6,
                        "native_candidate": "platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0/candidate",
                        "route_outcome": "selected",
                        "appserver_status": "completed",
                        "actual_provider": "provider",
                    }
                    Path(command[8]).write_text(
                        json.dumps(
                            {
                                "schema_version": 1,
                                "gate": command[5],
                                "nonce": command[6],
                                "status": "passed",
                                "warnings": [],
                                "candidate_bindings": json.loads(command[9]),
                                "driver_sha256": uat._file_sha(Path(command[3])),
                                "details": details,
                            }
                        )
                    )
                    changed = (
                        repository_root / uat.VARIANTS["native"] / changed_relative
                    )
                    changed.write_bytes(changed.read_bytes() + b"\n")
                    return subprocess.CompletedProcess(command, 0, b"", b"")

                with (
                    mock.patch.object(uat.subprocess, "run", side_effect=fake),
                    self.assertRaisesRegex(uat.UatError, "post-execution"),
                ):
                    uat._run_driver(repository, "unit", BINDINGS, 1)

    def test_worker_rechecks_candidate_bindings_after_candidate_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repository = candidate_copy(Path(tmp))
            bindings = uat._expected_worker_bindings(BINDINGS)
            with tempfile.TemporaryDirectory(prefix="zcode-uat-driver-") as driver_tmp:
                result = Path(driver_tmp) / "result.json"

                def mutate_candidate(_repository: Path) -> dict[str, object]:
                    skill = (
                        repository
                        / uat.VARIANTS["native"]
                        / "candidate/project/.zcode/skills/mb-dispatch/SKILL.md"
                    )
                    skill.write_bytes(skill.read_bytes() + b"\n")
                    return {
                        "required_callables": 6,
                        "native_candidate": "candidate",
                        "route_outcome": "selected",
                        "appserver_status": "completed",
                        "actual_provider": "provider",
                    }

                with mock.patch.dict(uat.DRIVERS, {"unit": mutate_candidate}):
                    code = uat._driver_main(
                        "unit",
                        "nonce",
                        repository.resolve(),
                        result.resolve(),
                        json.dumps(bindings),
                    )
                self.assertEqual(code, 1)
                self.assertFalse(result.exists())


if __name__ == "__main__":
    unittest.main()
